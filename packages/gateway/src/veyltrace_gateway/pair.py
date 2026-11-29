"""`python -m veyltrace_gateway pair`: mint the bearer token and print how a device connects (06 §3.6).

Why it always mints: only the token's SHA-256 is stored, so an old token cannot be shown again.
Pairing therefore rotates the token, and devices paired before must pair again.

The device gets the gateway URL and the token as text and as a terminal QR code. The QR code holds
one JSON object, `{"url": ..., "token": ..., "veyltrace_pair": 1}` (sorted keys, no spaces), never a
URL with the token in its query, so the token cannot end up in a server or proxy log. `--json`
prints one line for a launcher (the desktop app draws its own QR code from `pair`).

The token is printed to stdout on purpose and is never logged.
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import socket
import sys
from collections.abc import Sequence
from dataclasses import replace
from typing import Final, TextIO
from urllib.parse import urlsplit

import segno

from veyltrace_core.errors import ConfigError
from veyltrace_gateway.auth import mint_token, store_token
from veyltrace_gateway.settings import GatewaySettings, is_loopback, load_settings

__all__ = ["PAIR_VERSION", "gateway_url", "lan_address", "loopback_warning", "main", "pair_payload"]

#: Version of the QR payload; a client refuses a version it does not know.
PAIR_VERSION: Final = 1
#: RFC 5737 TEST-NET-1: connecting a UDP socket to it picks the outgoing interface without
#: sending a packet, which tells the LAN address of a wildcard bind.
_PROBE: Final = ("192.0.2.1", 9)
_FALLBACK_HOST: Final = "127.0.0.1"
_IPV6: Final = 6
_SCHEMES: Final = ("http://", "https://")
_USAGE_EXIT: Final = 2


def lan_address() -> str:
    """This machine's address on its default route, or 127.0.0.1 without a network."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(_PROBE)
            return str(probe.getsockname()[0])
    except OSError:
        return _FALLBACK_HOST


def _url_host(host: str) -> str:
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host
    if address.is_unspecified:
        return lan_address()
    return f"[{address}]" if address.version == _IPV6 else str(address)


def gateway_url(settings: GatewaySettings) -> str:
    """The origin a device should use for this bind: https with TLS keys, a wildcard bind
    (0.0.0.0, ::) replaced by the LAN address."""
    scheme = "https" if settings.tls_cert is not None else "http"
    return f"{scheme}://{_url_host(settings.host)}:{settings.port}"


def loopback_warning(url: str) -> str | None:
    """A warning when `url` names this machine only, which another device cannot reach."""
    host = urlsplit(url).hostname
    if host is None or not is_loopback(host):
        return None
    return (
        f"warning: {url} is a loopback address, which another device cannot use. Pass --host "
        "0.0.0.0 (with --allow-lan when starting the gateway), or --url with the name the device "
        "reaches, e.g. --url https://<name>.ts.net behind `tailscale serve` (06 §3.6)."
    )


def pair_payload(url: str, token: str) -> str:
    """The QR code's text: compact JSON, sorted keys."""
    body = {"token": token, "url": url, "veyltrace_pair": PAIR_VERSION}
    return json.dumps(body, sort_keys=True, separators=(",", ":"))


def _parse(argv: Sequence[str]) -> argparse.Namespace:
    ap = argparse.ArgumentParser(prog="python -m veyltrace_gateway pair", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)  # fmt: skip
    ap.add_argument("--url", help="origin the device should use (default: from gateway.api.host/port)")
    ap.add_argument("--host", help="host the gateway will bind (default: gateway.api.host)")
    ap.add_argument("--port", type=int, help="port the gateway will bind (default: gateway.api.port)")
    ap.add_argument("--json", action="store_true", help="print one JSON line, no QR code")
    ap.add_argument("--no-qr", action="store_true", help="print the URL and token only")
    return ap.parse_args(list(argv))


def _write(out: TextIO, url: str, token: str, *, qr: bool, where: str) -> None:
    out.write("Paired. On the device, scan the QR code or enter:\n")
    out.write(f"  URL:   {url}\n  Token: {token}\n\n")
    if qr:
        segno.make(pair_payload(url, token), error="m").terminal(out=out, compact=True)
        out.write("\n")
    out.write(
        f"Only the token's SHA-256 is stored ({where}); devices paired before must pair again.\n"
        "Start or restart the gateway to use it, e.g. `python -m veyltrace_gateway --allow-lan "
        "--host 0.0.0.0`. Over plain HTTP the token can be read on the network: prefer TLS keys, "
        "`tailscale serve` or a reverse proxy (06 §3.6).\n"
    )


def main(argv: Sequence[str] = (), out: TextIO | None = None) -> int:
    args = _parse(argv)
    if args.url is not None and not str(args.url).startswith(_SCHEMES):
        print(f"error: --url must start with http:// or https://, got {args.url!r}", file=sys.stderr)
        return _USAGE_EXIT
    stream = out if out is not None else sys.stdout
    reconfigure = getattr(stream, "reconfigure", None)
    if callable(reconfigure):  # Windows consoles default to cp1252; the QR code uses block glyphs
        reconfigure(encoding="utf-8")
    try:
        settings = load_settings()
        settings = replace(
            settings,
            host=args.host if args.host is not None else settings.host,
            port=args.port if args.port is not None else settings.port,
        )
        url = str(args.url).rstrip("/") if args.url is not None else gateway_url(settings)
        token = mint_token()
        where = store_token(token)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    warning = loopback_warning(url)
    if warning is not None:
        print(warning, file=sys.stderr)
    if args.json:
        line = {"pair": pair_payload(url, token), "token": token, "token_file": str(where), "url": url}
        stream.write(json.dumps(line, sort_keys=True) + "\n")
    else:
        _write(stream, url, token, qr=not args.no_qr, where=str(where))
    stream.flush()
    return 0
