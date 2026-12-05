"""Gateway settings from `config/gateway.yaml` and the bind rule (06 §3.6, §6).

Why: the gateway listens on loopback unless the operator asks for a LAN bind on purpose
(`--allow-lan`), and a LAN listener always speaks TLS and needs a device token
(`veyltrace_gateway.listeners`, `veyltrace_gateway.auth`).
Every value is checked here, before a socket is opened, and a bad value is a ConfigError (exit 4),
never a silent default.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, cast, get_args
from urllib.parse import urlsplit

from veyltrace_contracts.models import System
from veyltrace_core.config import load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.ids import AI_MODES, AIMode

__all__ = [
    "LOOPBACK_NAMES",
    "GatewaySettings",
    "ImportSettings",
    "LiveSettings",
    "McpSettings",
    "RateLimit",
    "SecuritySettings",
    "WatcherSettings",
    "auth_needed",
    "check_bind",
    "forwarded_hosts",
    "is_loopback",
    "lan_listener",
    "load_settings",
    "loopback_auth",
    "public_off_machine",
    "settings_from",
]

SECTION: Final = "gateway"
#: Host names that always mean this machine (06 §3.6); IP literals are checked with ipaddress.
LOOPBACK_NAMES: Final = frozenset({"localhost"})
_MAX_PORT: Final = 65535
_MIB: Final = 1024 * 1024  # the `*_mb` keys are MiB (06 §6)
_MAX_POLL_S: Final = 10  # an event stream that polls less often than this looks stuck
_MAX_PROBE_S: Final = 60  # a health probe slower than this is not a probe of a local runtime
#: MCP transports (06 §4): stdio for agents that launch the server, streamable HTTP on loopback.
MCP_TRANSPORTS: Final = ("stdio", "streamable-http")


@dataclass(frozen=True)
class LiveSettings:
    """The `live.*` keys of the OTLP receiver and its buffer (06 §3.3, §3.4, §6; X-10)."""

    otlp_host: str
    otlp_port: int
    #: Seconds the receiver keeps an idle HTTP connection open; longer than an OTLP client's own
    #: idle timeout, so the client closes first and never reuses a connection being closed.
    otlp_keep_alive_s: int
    max_body_mb: int
    buffer_minutes: int
    buffer_max_mb: int
    future_tolerance_s: int
    receiving_s: int
    snapshot_before_min: int
    ai_modes: tuple[AIMode, ...]
    #: Data seconds after the alert the watcher's snapshot holds (06 §3.4 step 1).
    settle_s: int
    #: `system` of the watcher's in-memory provisional manifest (03 §2.1 enum; 06 §3.4).
    system: System
    #: Live events `/live/events` keeps for reconnecting clients (06 §3.4).
    events_max: int
    #: Seconds between keep-alive comments on an idle `/live/events` stream (#685).
    events_keepalive_s: int


@dataclass(frozen=True)
class RateLimit:
    """One token bucket per client address: `burst` requests at once, refilled at `per_min`."""

    per_min: int
    burst: int


@dataclass(frozen=True)
class SecuritySettings:
    """The `security.*` keys: pairing codes, devices, rate limits and the audit log (06 §3.6, #685)."""

    #: How long a pairing code can be claimed, in seconds.
    pairing_ttl_s: int
    #: Wrong codes after which every pending code is cancelled.
    pairing_max_failures: int
    #: How often a device's last-seen time is written to disk at most, in seconds.
    last_seen_flush_s: int
    #: Size at which `audit.log` is rotated to `audit.1.log`, in MiB.
    audit_max_mb: int
    #: Rotated audit files kept (`audit.1.log` … `audit.<n>.log`); the oldest is deleted.
    audit_keep_files: int
    #: Largest `POST /pairing/claim` body, in bytes: the one route a token-required listener
    #: serves without a token, so its body is capped before it is read (#685 review).
    claim_body_max_bytes: int
    #: Pairing claims, failed authentications and state-changing requests per client address.
    claim_limit: RateLimit
    auth_failure_limit: RateLimit
    write_limit: RateLimit
    #: Audit lines a refusal without a token may cause per address (flood guard of the log).
    audit_refusal_limit: RateLimit


@dataclass(frozen=True)
class WatcherSettings:
    """The `watcher.*` keys of the live alert watcher (06 §3.4, §6)."""

    interval_s: int
    cooldown_s: int


@dataclass(frozen=True)
class ImportSettings:
    """The `imports.*` keys of the telemetry import (06 §3.7, #685)."""

    #: Largest import request body (all files together, as JSON), in MiB; bigger is 413.
    max_mb: int
    #: Files one import may carry.
    max_files: int
    #: Problems reported per file at most; the rest are counted, not listed.
    max_problems_per_file: int
    #: Export requests (lines) one import may carry, all files together; past it the import stops.
    max_requests: int

    @property
    def max_bytes(self) -> int:
        return self.max_mb * _MIB


@dataclass(frozen=True)
class McpSettings:
    """The `mcp.*` keys of the MCP server (06 §4, §6; X-12)."""

    #: `stdio` (default) or `streamable-http` on `http_host:http_port`, loopback only.
    transport: str
    #: How long a tool call waits for its run (diagnose, verify_hypothesis) or replay, in seconds.
    diagnose_timeout_s: float
    http_host: str
    http_port: int
    #: The local gateway that holds the live buffer; `diagnose({window_min})` asks it (06 §4).
    gateway_url: str
    #: How often a live diagnose polls the gateway for its run's state, in seconds.
    poll_s: float
    #: Claims one `verify_hypothesis` call may carry.
    max_claims: int
    #: How long one HTTP request to that gateway may take, in seconds; the run itself is polled.
    gateway_timeout_s: float


@dataclass(frozen=True)
class GatewaySettings:
    """The gateway keys X-00 reads (06 §6)."""

    host: str
    port: int
    cors_origins: tuple[str, ...]
    #: Origins of the phone app's webview (Tauri 2), added to CORS only while the bearer token is on:
    #: every Tauri 2 app shares them, so an open loopback gateway must not trust them (§3.6).
    app_origins: tuple[str, ...]
    default_ai_mode: AIMode
    live_enabled: bool
    page_limit_max: int
    evidence_limit: int
    #: Cases and runs `GET /search` returns each when the request gives no limit (06 §3.2).
    search_limit: int
    series_max_points: int
    events_poll_s: float
    live: LiveSettings
    watcher: WatcherSettings
    #: The built console (`console/dist`), or None to serve no console (§3.6). A relative path is
    #: resolved against the parent of the config directory (the repo root in a checkout).
    console_dist: str | None
    #: Host-header values accepted while the bind is loopback (DNS-rebinding guard, §3.6). A
    #: non-loopback name here (one `tailscale serve` or a proxy forwards) turns the token on.
    allowed_hosts: tuple[str, ...]
    #: Require the bearer token on a loopback bind too; a non-loopback bind, a non-loopback name in
    #: `allowed_hosts` or a non-loopback `public_url` always requires it (`auth_needed`).
    auth_required: bool
    #: TLS certificate and key (PEM); both or neither. Relative paths are under the data root.
    tls_cert: str | None
    tls_key: str | None
    #: Generate a self-signed certificate for a non-loopback listener without tls_cert (#685).
    tls_auto: bool
    #: The second, HTTPS-only listener for other devices (mode b), or None; `--lan-port` sets it.
    lan_host: str
    lan_port: int | None
    #: The origin other devices use when it differs from this machine's LAN address (Docker port
    #: mapping, `tailscale serve`, a reverse proxy), or None to derive it. A non-loopback host here
    #: turns the token on for the loopback listener too (`loopback_auth`).
    public_url: str | None
    #: Health's LLM runtime probe (06 §3.2, §7): on or off, its timeout and how long an answer is
    #: reused, in seconds.
    health_probe: bool
    health_probe_timeout_s: float
    health_probe_ttl_s: float
    #: The captured console responses `--fixtures` serves (06 §5.5), relative like console_dist.
    fixtures_dir: str
    #: The MCP server's keys (06 §4).
    mcp: McpSettings
    #: Pairing, devices, rate limits and the audit log (#685).
    security: SecuritySettings
    #: The telemetry import's limits (06 §3.7, #685).
    imports: ImportSettings


def _get(body: Mapping[str, Any], dotted: str) -> object:
    node: object = body
    for part in dotted.split("."):
        if not isinstance(node, Mapping) or part not in node:
            msg = f"config/gateway.yaml: missing key {dotted}"
            raise ConfigError(msg)
        node = cast(Mapping[str, object], node)[part]
    return node


def settings_from(body: Mapping[str, Any]) -> GatewaySettings:
    """Validate the section body; every key is required (no hidden defaults)."""
    host, port = _get(body, "api.host"), _get(body, "api.port")
    origins, mode, live = (
        _get(body, "api.cors_origins"),
        _get(body, "jobs.default_ai_mode"),
        _get(body, "live.enabled"),
    )
    if not isinstance(host, str) or not host:
        raise ConfigError(f"gateway.api.host must be a non-empty string, got {host!r}")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port <= _MAX_PORT:
        raise ConfigError(f"gateway.api.port must be an int in 1..{_MAX_PORT}, got {port!r}")
    if not isinstance(origins, list | tuple) or not all(isinstance(o, str) and o for o in origins):
        raise ConfigError(f"gateway.api.cors_origins must be a list of origins, got {origins!r}")
    apps = _get(body, "api.app_origins")
    if not isinstance(apps, list | tuple) or not all(isinstance(o, str) and o for o in apps):
        raise ConfigError(f"gateway.api.app_origins must be a list of origins, got {apps!r}")
    if mode not in AI_MODES:
        raise ConfigError(f"gateway.jobs.default_ai_mode must be one of {AI_MODES}, got {mode!r}")
    if not isinstance(live, bool):
        raise ConfigError(f"gateway.live.enabled must be a bool, got {live!r}")
    limit_max, evidence = _positive(body, "api.page_limit_max"), _positive(body, "api.evidence_limit")
    if evidence > limit_max:
        raise ConfigError(f"gateway.api.evidence_limit {evidence} exceeds api.page_limit_max {limit_max}")
    search = _positive(body, "api.search_limit")
    if search > limit_max:
        raise ConfigError(f"gateway.api.search_limit {search} exceeds api.page_limit_max {limit_max}")
    return GatewaySettings(
        host=host,
        port=port,
        cors_origins=tuple(cast(list[str], origins)),
        app_origins=tuple(cast(list[str], apps)),
        default_ai_mode=cast(AIMode, mode),
        live_enabled=live,
        page_limit_max=limit_max,
        evidence_limit=evidence,
        search_limit=search,
        series_max_points=_positive(body, "api.series_max_points"),
        events_poll_s=_poll(body),
        live=_live(body),
        watcher=WatcherSettings(
            interval_s=_positive(body, "watcher.interval_s"),
            cooldown_s=_positive(body, "watcher.cooldown_s"),
        ),
        console_dist=_optional_path(body, "api.console_dist"),
        allowed_hosts=_hosts(body),
        auth_required=_bool(body, "api.auth_required"),
        **_tls(body),
        tls_auto=_bool(body, "api.tls_auto"),
        lan_host=_lan_host(body),
        lan_port=_optional_port(body, "api.lan_port"),
        public_url=_public_url(body),
        health_probe=_bool(body, "api.health_probe"),
        health_probe_timeout_s=_seconds(body, "api.health_probe_timeout_s", _MAX_PROBE_S),
        health_probe_ttl_s=_seconds(body, "api.health_probe_ttl_s", None),
        fixtures_dir=_path(body, "api.fixtures_dir"),
        mcp=_mcp(body),
        security=_security(body),
        imports=ImportSettings(
            max_mb=_positive(body, "imports.max_mb"),
            max_files=_positive(body, "imports.max_files"),
            max_problems_per_file=_positive(body, "imports.max_problems_per_file"),
            max_requests=_positive(body, "imports.max_requests"),
        ),
    )


def _optional_port(body: Mapping[str, Any], dotted: str) -> int | None:
    value = _get(body, dotted)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 < value <= _MAX_PORT:
        raise ConfigError(f"gateway.{dotted} must be null or an int in 1..{_MAX_PORT}, got {value!r}")
    return value


def _public_url(body: Mapping[str, Any]) -> str | None:
    """An `http(s)://host[:port]` origin with nothing after it, or None."""
    value = _get(body, "api.public_url")
    if value is None:
        return None
    if not isinstance(value, str) or not _plain_origin(value):
        raise ConfigError(f"gateway.api.public_url must be null or an http(s) origin, got {value!r}")
    return value.rstrip("/")


def _plain_origin(url: str) -> bool:
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    plain = not (parts.path.strip("/") or parts.query or parts.fragment or parts.username or parts.password)
    return parts.scheme in ("http", "https") and bool(parts.hostname) and plain and port != 0


def _lan_host(body: Mapping[str, Any]) -> str:
    """The LAN listener's address: never loopback (that is api.host's job)."""
    host = _get(body, "api.lan_host")
    if not isinstance(host, str) or not host or is_loopback(host):
        raise ConfigError(f"gateway.api.lan_host must be a non-loopback address, got {host!r}")
    return host


def _limit(body: Mapping[str, Any], dotted: str) -> RateLimit:
    return RateLimit(per_min=_positive(body, f"{dotted}.per_min"), burst=_positive(body, f"{dotted}.burst"))


def _security(body: Mapping[str, Any]) -> SecuritySettings:
    return SecuritySettings(
        pairing_ttl_s=_positive(body, "security.pairing_ttl_s"),
        pairing_max_failures=_positive(body, "security.pairing_max_failures"),
        last_seen_flush_s=_positive(body, "security.last_seen_flush_s"),
        audit_max_mb=_positive(body, "security.audit_max_mb"),
        audit_keep_files=_positive(body, "security.audit_keep_files"),
        claim_body_max_bytes=_positive(body, "security.claim_body_max_bytes"),
        claim_limit=_limit(body, "security.rate_limits.claim"),
        auth_failure_limit=_limit(body, "security.rate_limits.auth_failures"),
        write_limit=_limit(body, "security.rate_limits.writes"),
        audit_refusal_limit=_limit(body, "security.rate_limits.audit_refusals"),
    )


def _mcp(body: Mapping[str, Any]) -> McpSettings:
    """The MCP keys; the HTTP transport binds loopback only (it has no auth, 06 §4), and the
    gateway URL must be a loopback http(s) origin, so a tool call never reaches another host."""
    transport, host = _get(body, "mcp.transport"), _get(body, "mcp.http_host")
    port, url = _get(body, "mcp.http_port"), _get(body, "mcp.gateway_url")
    if transport not in MCP_TRANSPORTS:
        raise ConfigError(f"gateway.mcp.transport must be one of {MCP_TRANSPORTS}, got {transport!r}")
    if not isinstance(host, str) or not is_loopback(host):
        raise ConfigError(f"gateway.mcp.http_host must be a loopback address, got {host!r}")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port <= _MAX_PORT:
        raise ConfigError(f"gateway.mcp.http_port must be an int in 1..{_MAX_PORT}, got {port!r}")
    if not isinstance(url, str) or not _loopback_origin(url):
        raise ConfigError(f"gateway.mcp.gateway_url must be a loopback http(s) origin, got {url!r}")
    return McpSettings(
        transport=transport,
        diagnose_timeout_s=_seconds(body, "mcp.diagnose_timeout_s", None),
        http_host=host,
        http_port=port,
        gateway_url=url.rstrip("/"),
        poll_s=_seconds(body, "mcp.poll_s", _MAX_POLL_S),
        max_claims=_positive(body, "mcp.max_claims"),
        gateway_timeout_s=_seconds(body, "mcp.gateway_timeout_s", None),
    )


def _loopback_origin(url: str) -> bool:
    """`http(s)://<loopback host>[:port]` with no path, query, fragment or credentials."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    host = parts.hostname
    plain = not (parts.path.strip("/") or parts.query or parts.fragment or parts.username or parts.password)
    return (
        parts.scheme in ("http", "https") and host is not None and is_loopback(host) and plain and port != 0
    )


def _seconds(body: Mapping[str, Any], dotted: str, maximum: float | None) -> float:
    value = _get(body, dotted)
    if (
        isinstance(value, bool)
        or not isinstance(value, int | float)
        or not value > 0
        or (maximum is not None and value > maximum)
    ):
        bound = f"(0, {maximum}]" if maximum is not None else "> 0"
        raise ConfigError(f"gateway.{dotted} must be seconds in {bound}, got {value!r}")
    return float(value)


def _path(body: Mapping[str, Any], dotted: str) -> str:
    value = _optional_path(body, dotted)
    if value is None:
        raise ConfigError(f"gateway.{dotted} must be a path string, got null")
    return value


def _optional_path(body: Mapping[str, Any], dotted: str) -> str | None:
    value = _get(body, dotted)
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"gateway.{dotted} must be a path string or null, got {value!r}")
    return value


def _bool(body: Mapping[str, Any], dotted: str) -> bool:
    value = _get(body, dotted)
    if not isinstance(value, bool):
        raise ConfigError(f"gateway.{dotted} must be a bool, got {value!r}")
    return value


def _hosts(body: Mapping[str, Any]) -> tuple[str, ...]:
    """Lower-case host names or IP literals without a port; an empty list would refuse everything."""
    hosts = _get(body, "api.allowed_hosts")
    if (
        not isinstance(hosts, list | tuple)
        or not hosts
        or not all(isinstance(h, str) and h and h == h.strip().lower() for h in hosts)
    ):
        raise ConfigError(
            f"gateway.api.allowed_hosts must be a non-empty list of lower-case hosts, got {hosts!r}"
        )
    found = tuple(cast(list[str], hosts))
    if any(_has_port(h) for h in found):
        raise ConfigError(f"gateway.api.allowed_hosts lists hosts without a port, got {hosts!r}")
    return found


def _has_port(host: str) -> bool:
    if host.startswith("["):
        return not host.endswith("]")
    return ":" in host


def _tls(body: Mapping[str, Any]) -> dict[str, str | None]:
    cert, key = _optional_path(body, "api.tls_cert"), _optional_path(body, "api.tls_key")
    if (cert is None) != (key is None):
        raise ConfigError("gateway.api.tls_cert and api.tls_key must be set together or both null")
    return {"tls_cert": cert, "tls_key": key}


def _live(body: Mapping[str, Any]) -> LiveSettings:
    host, port = _get(body, "live.otlp_host"), _get(body, "live.otlp_port")
    if not isinstance(host, str) or not host:
        raise ConfigError(f"gateway.live.otlp_host must be a non-empty string, got {host!r}")
    if isinstance(port, bool) or not isinstance(port, int) or not 0 < port <= _MAX_PORT:
        raise ConfigError(f"gateway.live.otlp_port must be an int in 1..{_MAX_PORT}, got {port!r}")
    return LiveSettings(
        otlp_host=host,
        otlp_port=port,
        otlp_keep_alive_s=_positive(body, "live.otlp_keep_alive_s"),
        max_body_mb=_positive(body, "live.max_body_mb"),
        buffer_minutes=_positive(body, "live.buffer_minutes"),
        buffer_max_mb=_positive(body, "live.buffer_max_mb"),
        future_tolerance_s=_positive(body, "live.future_tolerance_s"),
        receiving_s=_positive(body, "live.receiving_s"),
        snapshot_before_min=_positive(body, "live.snapshot_before_min"),
        ai_modes=_live_modes(body),
        settle_s=_non_negative(body, "live.settle_s"),
        system=_system(body),
        events_max=_positive(body, "live.events_max"),
        events_keepalive_s=_positive(body, "live.events_keepalive_s"),
    )


def _system(body: Mapping[str, Any]) -> System:
    value = _get(body, "live.system")
    systems = get_args(System)
    if value not in systems:
        raise ConfigError(f"gateway.live.system must be one of {systems}, got {value!r}")
    return cast(System, value)


def _non_negative(body: Mapping[str, Any], dotted: str) -> int:
    value = _get(body, dotted)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConfigError(f"gateway.{dotted} must be an int >= 0, got {value!r}")
    return value


def _live_modes(body: Mapping[str, Any]) -> tuple[AIMode, ...]:
    """Non-empty, distinct, AI off first (06 §3.4: the AI-off verdict appears first); no replay,
    since a new snapshot has no cassette."""
    modes = _get(body, "live.ai_modes")
    found = tuple(cast(list[object], modes)) if isinstance(modes, list | tuple) else None
    if found not in (("off",), ("off", "record")):
        raise ConfigError(f"gateway.live.ai_modes must be [off] or [off, record], got {modes!r}")
    return cast(tuple[AIMode, ...], found)


def _poll(body: Mapping[str, Any]) -> float:
    workers, poll = _get(body, "jobs.workers"), _get(body, "api.events_poll_s")
    if workers != 1:  # one run at a time: RAM and the single LLM slot (06 §2)
        raise ConfigError(f"gateway.jobs.workers must be 1 in v1, got {workers!r}")
    if isinstance(poll, bool) or not isinstance(poll, int | float) or not 0 < poll <= _MAX_POLL_S:
        raise ConfigError(f"gateway.api.events_poll_s must be in (0, {_MAX_POLL_S}], got {poll!r}")
    return float(poll)


def _positive(body: Mapping[str, Any], dotted: str) -> int:
    value = _get(body, dotted)
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ConfigError(f"gateway.{dotted} must be an int >= 1, got {value!r}")
    return value


def load_settings(config_dir: Path | None = None) -> GatewaySettings:
    """`config/gateway.yaml` (found from the CWD unless `config_dir` is given)."""
    return settings_from(load_section_file(SECTION, config_dir=config_dir))


def is_loopback(host: str) -> bool:
    """True for `localhost` and loopback IP literals (127.0.0.0/8, ::1); no DNS lookup."""
    if host.lower() in LOOPBACK_NAMES:
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def check_bind(host: str, *, allow_lan: bool) -> None:
    """Refuse a non-loopback bind unless `--allow-lan` was given (06 §3.6). Such a listener always
    needs a device token (`guard.Security.token_required`) and speaks TLS (`listeners`)."""
    if not allow_lan and not is_loopback(host):
        msg = f"refusing to bind {host!r}: not loopback; pass --allow-lan (needs a paired token, 06 §3.6)"
        raise ConfigError(msg)


def forwarded_hosts(settings: GatewaySettings) -> tuple[str, ...]:
    """The `api.allowed_hosts` names that are not loopback: names a same-host forwarder such as
    `tailscale serve` or a reverse proxy passes on, so clients on other machines reach the API."""
    return tuple(h for h in settings.allowed_hosts if not is_loopback(h))


def lan_listener(settings: GatewaySettings) -> tuple[str, int] | None:
    """The listener other devices use, `(host, port)`: the main one when `api.host` is not
    loopback, else the second one on `lan_host:lan_port`, else None (loopback only)."""
    if not is_loopback(settings.host):
        return settings.host, settings.port
    if settings.lan_port is not None:
        return settings.lan_host, settings.lan_port
    return None


def public_off_machine(settings: GatewaySettings) -> bool:
    """Whether `api.public_url` names a host other than this machine: the gateway is then advertised
    to other devices (the pairing QR code), through a forwarder or a reverse proxy."""
    if settings.public_url is None:
        return False
    host = urlsplit(settings.public_url).hostname
    return host is None or not is_loopback(host)


def auth_needed(settings: GatewaySettings) -> bool:
    """The bearer token is required whenever the API is reachable off this machine (06 §3.6): on a
    non-loopback bind or a LAN listener (`lan_port`), and on loopback whenever `loopback_auth` is."""
    return lan_listener(settings) is not None or loopback_auth(settings)


def loopback_auth(settings: GatewaySettings) -> bool:
    """Whether requests on the loopback listener need the token too: api.auth_required, a forwarded
    name in `api.allowed_hosts`, or an `api.public_url` off this machine while there is no LAN
    listener. The last one matters behind a reverse proxy that rewrites Host to 127.0.0.1 (nginx's
    default `proxy_pass`): its requests pass the Host allowlist, so without it every remote client
    would be the local admin (#685 review). With a LAN listener (`lan_port`), `public_url` names
    that listener (a Tailscale address, a NAT rule), which always needs the token; the loopback
    listener then stays the desktop's own window, as in setup b."""
    proxied = public_off_machine(settings) and lan_listener(settings) is None
    return settings.auth_required or bool(forwarded_hosts(settings)) or proxied
