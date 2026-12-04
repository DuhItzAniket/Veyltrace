"""The admin commands of the gateway (06 §3.6; ADR 20261204-ak-connections-and-security):

- `python -m veyltrace_gateway pair [--admin] [--url URL] [--json]`: make a one-time pairing code and
  print it, the URL, the certificate fingerprint and a terminal QR code. A device scans the code (or
  the person types the URL and the code) and gets its own token from the gateway.
- `python -m veyltrace_gateway devices [list]`, `devices revoke <device_id>` and `devices rename
  <device_id> <name>`: list, revoke and rename paired devices. A revoke takes effect on the device's
  next request, also in a running gateway; a rename shows in its device list at the next request.
- `python -m veyltrace_gateway audit verify`: check the audit log's hash chain.

Why the CLI can do this without the gateway's API: codes and devices are one file each under
`${VEYLTRACE_DATA}/gateway/` (`pairing.py`, `devices.py`), which the running gateway reads. So the
command works before the gateway starts, and from `docker exec` on a server.

The code is printed to stdout on purpose (it is valid for `security.pairing_ttl_s` and works once)
and is never logged. No token is ever printed: the device receives its own when it claims the code.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from typing import Final, TextIO
from urllib.parse import urlsplit

import segno

from veyltrace_core.config import data_root
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.audit import AuditLog, verify
from veyltrace_gateway.devices import DeviceRegistry, NotRenamable
from veyltrace_gateway.listeners import plan_listeners, url_host
from veyltrace_gateway.pairing import PairingCodes
from veyltrace_gateway.pairing_routes import PAIR_VERSION, pair_payload
from veyltrace_gateway.settings import GatewaySettings, is_loopback, load_settings
from veyltrace_gateway.tls import format_fingerprint

__all__ = ["PAIR_VERSION", "gateway_url", "loopback_warning", "main", "pair_payload"]

_SCHEMES: Final = ("http://", "https://")
_USAGE_EXIT: Final = 2
_NOT_FOUND_EXIT: Final = 1
_BROKEN_EXIT: Final = 1
_REVOKE_FAILED_EXIT: Final = 1


def gateway_url(settings: GatewaySettings) -> str:
    """The origin of this machine's main listener (https with TLS keys, a wildcard bind replaced
    by the LAN address): what a device uses when there is no LAN listener (adb reverse)."""
    scheme = "https" if settings.tls_cert is not None or not is_loopback(settings.host) else "http"
    return f"{scheme}://{url_host(settings.host)}:{settings.port}"


def loopback_warning(url: str) -> str | None:
    """A warning when `url` names this machine only, which another device cannot use (except over
    `adb reverse`)."""
    host = urlsplit(url).hostname
    if host is None or not is_loopback(host):
        return None
    return (
        f"warning: {url} is a loopback address, which another device can use only through `adb "
        "reverse`. Start the gateway with --allow-lan --lan-port 8443 (or set api.public_url, e.g. "
        "https://<name>.ts.net behind `tailscale serve`) and pair again (06 §3.6)."
    )


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m veyltrace_gateway", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    sub = ap.add_subparsers(dest="command", required=True)
    pair = sub.add_parser("pair", help="make a one-time pairing code")
    pair.add_argument("--url", help="origin the device should use (default: the LAN listener's)")
    pair.add_argument("--host", help="host the gateway will bind (default: gateway.api.host)")
    pair.add_argument("--port", type=int, help="port the gateway will bind (default: gateway.api.port)")
    pair.add_argument("--lan-port", type=int, help="the LAN listener's port (default: gateway.api.lan_port)")
    pair.add_argument("--admin", action="store_true", help="the device may itself pair and revoke devices")
    pair.add_argument("--json", action="store_true", help="print one JSON line, no QR code")
    pair.add_argument("--no-qr", action="store_true", help="print the text only")
    devices = sub.add_parser("devices", help="list, revoke or rename paired devices")
    devices.add_argument("action", nargs="?", choices=("list", "revoke", "rename"), default="list")
    devices.add_argument(
        "device_id", nargs="?", help="the device to revoke or rename (16 hex, from `devices list`)"
    )
    devices.add_argument("name", nargs="*", help="rename: the new name (words are joined with spaces)")
    devices.add_argument("--json", action="store_true", help="print JSON")
    audit = sub.add_parser("audit", help="check the audit log")
    audit.add_argument("action", choices=("verify",))
    return ap.parse_args(list(argv))


def _utf8(stream: TextIO) -> None:
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):  # Windows consoles default to cp1252; the QR code uses block glyphs
        reconfigure(encoding="utf-8")


def _audit(settings: GatewaySettings) -> AuditLog:
    sec = settings.security
    return AuditLog(data_root() / "gateway" / "audit.log", max_mb=sec.audit_max_mb, keep=sec.audit_keep_files)


def _pair(args: argparse.Namespace, out: TextIO) -> int:
    if args.url is not None and not str(args.url).startswith(_SCHEMES):
        print(f"error: --url must start with http:// or https://, got {args.url!r}", file=sys.stderr)
        return _USAGE_EXIT
    settings = load_settings()
    settings = replace(
        settings,
        host=args.host if args.host is not None else settings.host,
        port=args.port if args.port is not None else settings.port,
        lan_port=args.lan_port if args.lan_port is not None else settings.lan_port,
    )
    data = data_root()
    plan = plan_listeners(settings, data)  # makes the certificate now, so its pin is known
    fingerprint = plan.info.fingerprint if plan.info is not None else None
    if args.url is not None:
        url = str(args.url).rstrip("/")
        if url.startswith("http://"):
            fingerprint = None
    else:
        url = plan.info.url if plan.info is not None else gateway_url(settings)
    if url.startswith("http://") and not is_loopback(urlsplit(url).hostname or ""):
        print(f"error: {url} is plain HTTP off this machine; only loopback may be plain HTTP (06 §3.6)",
              file=sys.stderr)  # fmt: skip
        return _USAGE_EXIT
    scope = "admin" if args.admin else "device"
    sec = settings.security
    codes = PairingCodes(data / "gateway", ttl_s=sec.pairing_ttl_s, max_failures=sec.pairing_max_failures)
    code, expires = codes.create(scope)
    _audit(settings).write("pairing_code_created", client="cli", scope=scope)
    warning = loopback_warning(url)
    if warning is not None:
        print(warning, file=sys.stderr)
    payload = pair_payload(url, code, fingerprint)
    minutes = max(1, round(sec.pairing_ttl_s / 60))
    if args.json:
        line = {
            "code": code, "expires_at": int(expires), "expires_in_s": sec.pairing_ttl_s,
            "fingerprint": fingerprint, "pair": payload, "scope": scope, "url": url,
        }  # fmt: skip
        out.write(json.dumps(line, sort_keys=True) + "\n")
        return 0
    out.write(f"Pairing code (valid {minutes} min, works once): {code}\n")
    out.write(f"  URL:         {url}\n")
    if fingerprint is not None:
        out.write(f"  Certificate: {format_fingerprint(fingerprint)}\n")
    out.write(f"  Scope:       {scope}\n\n")
    if not args.no_qr:
        out.write("In the phone app, tap Scan QR code and point it at this code:\n")
        segno.make(payload, error="m").terminal(out=out, compact=True)
        out.write("\n")
    out.write(
        "Or type the URL and the code on the device's Connection screen, and check that the "
        "certificate it shows matches the one above.\n"
    )
    return 0


def _rename(
    args: argparse.Namespace, registry: DeviceRegistry, settings: GatewaySettings, out: TextIO
) -> int:
    name = " ".join(args.name)
    if args.device_id is None or name.strip() == "":
        print("error: devices rename needs a device id and a name (see `devices list`)", file=sys.stderr)
        return _USAGE_EXIT
    try:
        renamed = registry.rename(str(args.device_id), name)
    except NotRenamable:
        print(
            "error: the token paired before v1.1 has no name of its own; pair that device again to name it",
            file=sys.stderr,
        )
        return _USAGE_EXIT
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return _USAGE_EXIT
    except OSError as exc:  # the file could not be written: the old name stays
        print(f"error: could not rename {args.device_id}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return _REVOKE_FAILED_EXIT
    if renamed is None:
        print(f"error: no paired device has id {args.device_id!r}", file=sys.stderr)
        return _NOT_FOUND_EXIT
    before, after = renamed
    if before.name != after.name:
        _audit(settings).write(
            "device_renamed", client="cli", device_id=after.device_id, device_name=after.name,
            old_name=before.name,
        )  # fmt: skip
    out.write(f"Renamed {before.name} ({after.device_id}) to {after.name}.\n")
    return 0


def _devices(args: argparse.Namespace, out: TextIO) -> int:
    settings = load_settings()
    registry = DeviceRegistry(data_root() / "gateway", flush_s=settings.security.last_seen_flush_s)
    if args.action == "rename":
        return _rename(args, registry, settings, out)
    if args.action != "rename" and args.name:
        # Only rename takes words after the id: a stray word after a revoke is a mistake, not a name.
        print(f"error: devices {args.action} takes no name: {' '.join(args.name)}", file=sys.stderr)
        return _USAGE_EXIT
    if args.action == "revoke":
        if args.device_id is None:
            print("error: devices revoke needs a device id (see `devices list`)", file=sys.stderr)
            return _USAGE_EXIT
        try:
            device = registry.revoke(str(args.device_id))
        except OSError as exc:  # the device file could not be deleted: it stays paired
            print(
                f"error: could not revoke {args.device_id}: {type(exc).__name__}: {exc}; the device is "
                "still paired, try again",
                file=sys.stderr,
            )
            return _REVOKE_FAILED_EXIT
        if device is None:
            print(f"error: no paired device has id {args.device_id!r}", file=sys.stderr)
            return _NOT_FOUND_EXIT
        _audit(settings).write(
            "device_revoked", client="cli", device_id=device.device_id, device_name=device.name, reason="cli"
        )
        out.write(f"Revoked {device.name} ({device.device_id}); its token stops working now.\n")
        return 0
    items = registry.devices()
    if args.json:
        rows = [
            {"device_id": d.device_id, "name": d.name, "scope": d.scope, "created_at": d.created_at,
             "last_seen_at": seen, "legacy": d.legacy}
            for d, seen in items
        ]  # fmt: skip
        out.write(json.dumps(rows, sort_keys=True) + "\n")
        return 0
    if not items:
        out.write("No device is paired. Run `python -m veyltrace_gateway pair` to pair one.\n")
        return 0
    for device, seen in items:
        out.write(
            f"{device.device_id}  {device.scope:<6}  paired {device.created_at or 'before v1.1':<20}  "
            f"last seen {seen or 'never':<20}  {device.name}\n"
        )
    return 0


def _audit_verify(out: TextIO) -> int:
    path = data_root() / "gateway" / "audit.log"
    status, count, broken = verify(path, keep=load_settings().security.audit_keep_files)
    if status == "ok":
        out.write(f"audit log ok: {count} lines, chain intact ({path})\n")
        return 0
    out.write(f"audit log BROKEN at line {broken} of {count} ({path}): a line was edited or removed\n")
    return _BROKEN_EXIT


def main(argv: Sequence[str] = (), out: TextIO | None = None) -> int:
    """`argv` starts with the subcommand (`pair`, `devices` or `audit`)."""
    args = _parse(argv)
    stream = out if out is not None else sys.stdout
    _utf8(stream)
    try:
        if args.command == "pair":
            code = _pair(args, stream)
        elif args.command == "devices":
            code = _devices(args, stream)
        else:
            code = _audit_verify(stream)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    stream.flush()
    return code
