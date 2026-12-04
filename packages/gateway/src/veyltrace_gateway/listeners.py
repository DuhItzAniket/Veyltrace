"""Which listeners the gateway opens, with which TLS files, and what other devices pair with (06 §3.6;
ADR 20261204-ak-connections-and-security). Shared by `python -m veyltrace_gateway` and `pair`.

- **Plain HTTP binds loopback only.** A non-loopback listener uses `api.tls_cert`/`api.tls_key`, or,
  with `api.tls_auto` (the default), a self-signed certificate generated once under
  `${VEYLTRACE_DATA}/gateway/tls/` (`veyltrace_gateway.tls`); with neither it is exit 4.
- The main listener (`api.host:api.port`) is the LAN listener when `api.host` is not loopback (the
  Docker setup). Otherwise a LAN listener exists only with `api.lan_port` (`--lan-port`): a second,
  HTTPS-only listener on `api.lan_host` beside the loopback one (the desktop-host setup).
- The pairing URL is `api.public_url` when set, else `https://<this machine's LAN address>:<LAN
  port>`. The fingerprint is the SHA-256 of the LAN listener's certificate. With no LAN listener but
  a `public_url` (`tailscale serve`, a reverse proxy with a public certificate), there is no pin.
"""

from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from veyltrace_core.config import data_path
from veyltrace_core.errors import ConfigError
from veyltrace_gateway.guard import LanInfo
from veyltrace_gateway.settings import GatewaySettings, is_loopback, lan_listener
from veyltrace_gateway.tls import ensure_certificate, fingerprint

__all__ = ["ListenerPlan", "configured_tls", "lan_address", "plan_listeners", "url_host"]

#: RFC 5737 TEST-NET-1: connecting a UDP socket to it picks the outgoing interface without
#: sending a packet, which tells the LAN address of a wildcard bind.
_PROBE: Final = ("192.0.2.1", 9)
_FALLBACK_HOST: Final = "127.0.0.1"
_IPV6: Final = 6


@dataclass(frozen=True)
class ListenerPlan:
    #: (cert, key) of the main listener, or None for plain HTTP (loopback only).
    main_tls: tuple[str, str] | None
    #: The second (LAN) listener, or None.
    lan: tuple[str, int] | None
    lan_tls: tuple[str, str] | None
    #: What a pairing QR code carries, or None when only this machine can connect.
    info: LanInfo | None
    #: A certificate was generated just now (every device must pair again).
    created: bool


def lan_address() -> str:
    """This machine's address on its default route, or 127.0.0.1 without a network."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(_PROBE)
            return str(probe.getsockname()[0])
    except OSError:
        return _FALLBACK_HOST


def url_host(host: str) -> str:
    """A bind address as a URL host: a wildcard (0.0.0.0, ::) becomes the LAN address, IPv6 gets
    brackets."""
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return host
    if address.is_unspecified:
        return lan_address()
    return f"[{address}]" if address.version == _IPV6 else str(address)


def configured_tls(settings: GatewaySettings) -> tuple[str, str] | None:
    """(cert, key) of `api.tls_cert`/`api.tls_key` as absolute paths that exist, or None; relative
    paths are under the data root, so a key never sits in the repo (AGENTS Never 6)."""
    if settings.tls_cert is None or settings.tls_key is None:
        return None
    found: list[str] = []
    for key, raw in (("api.tls_cert", settings.tls_cert), ("api.tls_key", settings.tls_key)):
        path = Path(raw).expanduser()
        path = path if path.is_absolute() else data_path(raw)
        if not path.is_file():
            raise ConfigError(f"gateway.{key}: no file at {path}")
        found.append(str(path))
    return found[0], found[1]


def plan_listeners(settings: GatewaySettings, data: Path | None = None) -> ListenerPlan:
    """The listeners of these settings (module docstring); may generate the certificate. `data`
    is the data root (default: `VEYLTRACE_DATA` or its default)."""
    configured = configured_tls(settings)
    lan = lan_listener(settings)
    created = False
    lan_tls: tuple[str, str] | None = None
    if lan is not None:
        if configured is not None:
            lan_tls = configured
        elif settings.tls_auto:
            cert, key, created = ensure_certificate(data, extra_ips=(lan_address(),))
            lan_tls = (str(cert), str(key))
        else:
            msg = (
                f"{lan[0]}:{lan[1]} is not loopback and plain HTTP binds loopback only (06 §3.6): set "
                "api.tls_cert/api.tls_key or api.tls_auto: true"
            )
            raise ConfigError(msg)
    main_is_lan = not is_loopback(settings.host)
    info: LanInfo | None = None
    if lan is not None and lan_tls is not None:
        url = settings.public_url or f"https://{url_host(lan[0])}:{lan[1]}"
        info = LanInfo(url=url, fingerprint=fingerprint(Path(lan_tls[0])))
    elif settings.public_url is not None:
        info = LanInfo(url=settings.public_url, fingerprint=None)
    return ListenerPlan(
        main_tls=lan_tls if main_is_lan else configured,
        lan=None if main_is_lan else lan,
        lan_tls=None if main_is_lan else lan_tls,
        info=info,
        created=created,
    )
