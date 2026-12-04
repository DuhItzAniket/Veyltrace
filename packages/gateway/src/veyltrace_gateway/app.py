"""The gateway's FastAPI app (06 §2, §3): `GET /api/v1/health` (X-00) and the read-only artifact
routes of finished runs (X-04, `veyltrace_gateway.runs`), the built console on the same origin and
the request guards of 06 §3.6, and the telemetry import (06 §3.7, `veyltrace_gateway.imports`).

The gateway holds no analysis logic (package rule 1). Health is computed once, when the app is
created, from config and the code commit; only `ai.reachable` (and so `status` and `reason`) and
`live.receiving` change, from the LLM runtime probe's cached answer (`veyltrace_gateway.probe`,
refreshed in a background thread) and the live buffer. An unreachable runtime degrades `status`
only when the configured defaults need the model (`ai_needed`, #685): with AI off or replay it is
a `reason`, not a degraded gateway. A request handler never calls an LLM, waits on the network or
starts a run. The lifespan starts the probe and the alert watcher, and at shutdown stops the
watcher, then closes the job runner, which kills a run in progress (`JobRunner.close`).

Middleware, outermost first: the Host-header allowlist (loopback listener only), the cross-site
guard (state-changing requests from another site or a form), the console's static files, CORS (per
listener), the token guard with the rate limits and the audit log, then the pairing claim's own
rate limit and body cap and the import's body cap (`veyltrace_gateway.auth`), so FastAPI never
parses an oversized claim or import, and never reads an import body without a valid token.
So a rebinding page is refused before anything else, a cross-site POST cannot start a run on an
open loopback gateway, the console loads without a token, and a 401 still carries CORS headers the
browser can read. The pairing and device routes (`pairing_routes`) sit beside the API routes.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Final

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from veyltrace_core.config import find_config_dir, load_config, load_section_file
from veyltrace_core.errors import ConfigError
from veyltrace_core.pipeline import code_commit, runs_root
from veyltrace_gateway import __version__
from veyltrace_gateway.api_models import ErrorBody, Health, HealthAI, HealthLive
from veyltrace_gateway.audit import AuditLog
from veyltrace_gateway.auth import BodyLimit, ClaimLimit, HostAllowlist, OriginGuard, TokenGuard
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.cases import case_router
from veyltrace_gateway.devices import DeviceRegistry
from veyltrace_gateway.errors import add_error_handlers
from veyltrace_gateway.guard import LanInfo, Listener, Security
from veyltrace_gateway.imports import IMPORTS_PATH, import_router, windows_from
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.live import live_router
from veyltrace_gateway.otlp import OtlpConverter, ReceiverCounters
from veyltrace_gateway.pairing import PairingCodes
from veyltrace_gateway.pairing_routes import pairing_router
from veyltrace_gateway.probe import ProviderProbe
from veyltrace_gateway.runs import run_router
from veyltrace_gateway.search import search_router
from veyltrace_gateway.session import LiveSession
from veyltrace_gateway.settings import GatewaySettings, load_settings
from veyltrace_gateway.snapshot import LIVE_DATASET
from veyltrace_gateway.static import ConsoleStatic
from veyltrace_gateway.submit import submit_router
from veyltrace_gateway.watcher import AlertWatcher

__all__ = [
    "API_PREFIX",
    "ERRORS",
    "HEALTH_PATH",
    "add_guards",
    "ai_needed",
    "build_health",
    "console_dist_path",
    "cors_allowed",
    "create_app",
    "disk_security",
    "health_now",
    "memory_security",
    "repo_path",
]

API_PREFIX: Final = "/api/v1"
HEALTH_PATH: Final = f"{API_PREFIX}/health"
LLM_SECTION: Final = "llm"
#: Every API route documents the 06 §3.1 error envelope, so OpenAPI shows the body actually sent;
#: 401 is the bearer-token refusal (§3.6), sent only while auth is on.
ERRORS: Final[dict[int | str, dict[str, Any]]] = {
    c: {"model": ErrorBody} for c in (401, 403, 404, 409, 422, 429, 503)
}
#: Routes the token guard lets through without a token: the probe, and the pairing claim (whose code
#: is the credential, rate limited per address and size-capped by `auth.ClaimLimit`).
CLAIM_PATH: Final = f"{API_PREFIX}/pairing/claim"
#: Paths the console's static files never answer: the API and FastAPI's own schema route.
_OPENAPI_PATH: Final = "/openapi.json"
_NOT_STATIC: Final = ("/api", _OPENAPI_PATH)
#: Last-Event-ID is not CORS-safelisted: the console resends it on every `/live/events` connect
#: (`0` on the first, to list the session log), so a cross-origin console (phone app, Vite) needs it.
_CORS_HEADERS: Final = ["Authorization", "Content-Type", "Last-Event-ID", "X-Veyltrace-Client"]


def build_health(settings: GatewaySettings, llm: Mapping[str, Any], commit: str) -> Health:
    """The static health envelope; `get_health` fills `live.receiving` from the buffer (X-10)."""
    provider, model = llm.get("provider"), llm.get("model")
    name = model.get("name") if isinstance(model, Mapping) else None
    if not isinstance(provider, str) or not isinstance(name, str):
        msg = f"config/llm.yaml needs provider and model.name strings, got {provider!r}, {name!r}"
        raise ConfigError(msg)
    return Health(
        status="ok",
        version=__version__,
        code_commit=commit,
        reason=None,
        ai=HealthAI(default_mode=settings.default_ai_mode, provider=provider, model=name, reachable=None),
        live=HealthLive(enabled=settings.live_enabled, receiving=False),
    )


def ai_needed(settings: GatewaySettings) -> bool:
    """Whether the configured defaults call the model: new runs record by default
    (`jobs.default_ai_mode: record`), or a live receiver whose snapshots also queue a `record` run
    (`live.ai_modes`). AI `replay` reads the run's cassette and never calls the model (08 §5.2)."""
    live_record = settings.live_enabled and "record" in settings.live.ai_modes
    return settings.default_ai_mode == "record" or live_record


def _reason(health: Health, settings: GatewaySettings) -> str:
    """One plain sentence on an unreachable model runtime, and on what it means here."""
    runtime = f"its model runtime ({health.ai.provider}) does not answer"
    if settings.default_ai_mode == "record":
        return (
            f"AI is on by default (jobs.default_ai_mode: record), but {runtime}; AI-off runs and "
            "replays still work."
        )
    if ai_needed(settings):
        return (
            f"Live diagnoses include an AI run (live.ai_modes: record), but {runtime}; AI-off runs "
            "and replays still work."
        )
    if settings.default_ai_mode == "replay":
        return (
            f"AI replays recorded answers by default (jobs.default_ai_mode: replay); {runtime}, which "
            "only AI record runs need."
        )
    return f"AI is off; {runtime}, which only AI record runs need."


def health_now(health: Health, reachable: bool | None, receiving: bool, settings: GatewaySettings) -> Health:
    """`health` with the probe's answer and the live buffer's state. An unreachable runtime is
    `degraded` only when `ai_needed(settings)`; it always sets `reason`."""
    unreachable = reachable is False
    return health.model_copy(
        update={
            "status": "degraded" if unreachable and ai_needed(settings) else "ok",
            "reason": _reason(health, settings) if unreachable else None,
            "ai": health.ai.model_copy(update={"reachable": reachable}),
            "live": health.live.model_copy(update={"receiving": receiving}),
        }
    )


def repo_path(raw: str, config_dir: Path | None = None) -> Path:
    """A configured path as an absolute one: relative values are under the parent of the config
    directory (the repo root in a checkout)."""
    path = Path(raw).expanduser()
    if path.is_absolute():
        return path
    base = Path(config_dir).resolve() if config_dir is not None else find_config_dir()
    return base.parent / path


def console_dist_path(settings: GatewaySettings, config_dir: Path | None = None) -> Path | None:
    """`api.console_dist` as an absolute path (`repo_path`); None when the console is off."""
    return None if settings.console_dist is None else repo_path(settings.console_dist, config_dir)


def memory_security(
    settings: GatewaySettings, token_sha256: str | None = None, lan: LanInfo | None = None
) -> Security:
    """A `Security` that keeps devices and codes in memory and writes no audit log: tests, the
    fixture gateway and `create_app(token_sha256=...)`; `token_sha256` is a v1.0 token."""
    sec = settings.security
    return Security(
        settings,
        DeviceRegistry(None, legacy_sha256=token_sha256, flush_s=sec.last_seen_flush_s),
        PairingCodes(None, ttl_s=sec.pairing_ttl_s, max_failures=sec.pairing_max_failures),
        AuditLog(None),
        lan=lan,
    )


def disk_security(settings: GatewaySettings, data: Path, lan: LanInfo | None = None) -> Security:
    """The `Security` of a served gateway: devices, pairing codes, `last_seen.json` and the audit
    log under `<data>/gateway/` (never in the repo or `runs/`)."""
    sec, root = settings.security, data / "gateway"
    return Security(
        settings,
        DeviceRegistry(root, flush_s=sec.last_seen_flush_s),
        PairingCodes(root, ttl_s=sec.pairing_ttl_s, max_failures=sec.pairing_max_failures),
        AuditLog(root / "audit.log", max_mb=sec.audit_max_mb, keep=sec.audit_keep_files),
        lan=lan,
    )


class _ListenerCors:
    """CORS per listener: the phone app's origins (`api.app_origins`) are allowed only on a listener
    that requires the token, since every Tauri 2 app on a machine shares them (06 §3.6)."""

    def __init__(self, app: Any, *, settings: GatewaySettings, security: Security) -> None:
        self._security = security
        self._apps: dict[bool, Any] = {
            needs: CORSMiddleware(
                app,
                allow_origins=list(cors_allowed(settings, token_on=needs)),
                allow_methods=["GET", "POST"],
                allow_headers=_CORS_HEADERS,
            )
            for needs in (False, True)
        }

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        listener: Listener = self._security.listener(scope) if scope["type"] == "http" else "loopback"
        await self._apps[self._security.token_required(listener)](scope, receive, send)


class _ListenerOrigins:
    """The cross-site guard with the same per-listener origin lists as `_ListenerCors`."""

    def __init__(self, app: Any, *, settings: GatewaySettings, security: Security) -> None:
        self._security = security
        self._guards = {
            needs: OriginGuard(app, allowed=cors_allowed(settings, token_on=needs), security=security)
            for needs in (False, True)
        }

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        listener: Listener = self._security.listener(scope) if scope["type"] == "http" else "loopback"
        await self._guards[self._security.token_required(listener)](scope, receive, send)


def add_guards(app: FastAPI, settings: GatewaySettings, security: Security, config_dir: Path | None) -> None:
    """The middleware of 06 §3.6 in the order of the module docstring, and the error envelope.
    Every listener that needs a token gets the token guard; with no device paired yet it refuses
    everything except the probe and the claim, so no entry point serves a LAN bind openly."""
    # add_middleware wraps from the inside out: the last one added runs first (module docstring).
    app.add_middleware(
        BodyLimit,
        path=IMPORTS_PATH,
        cap=settings.imports.max_bytes,
        message=(
            f"the files are larger than {settings.imports.max_mb} MiB together (imports.max_mb); "
            "import fewer or smaller files"
        ),
    )
    app.add_middleware(ClaimLimit, security=security, path=CLAIM_PATH)
    app.add_middleware(
        TokenGuard,
        security=security,
        prefix="/api",
        exempt=frozenset({HEALTH_PATH, CLAIM_PATH}),
        also=frozenset({_OPENAPI_PATH}),
    )
    app.add_middleware(_ListenerCors, settings=settings, security=security)
    dist = console_dist_path(settings, config_dir)
    if dist is not None:
        label = settings.console_dist or str(dist)
        app.add_middleware(ConsoleStatic, dist=dist, label=label, passthrough=_NOT_STATIC)
    app.add_middleware(_ListenerOrigins, settings=settings, security=security)
    app.add_middleware(HostAllowlist, allowed=settings.allowed_hosts, security=security)
    add_error_handlers(app)


def cors_allowed(settings: GatewaySettings, *, token_on: bool) -> tuple[str, ...]:
    """`api.cors_origins`, plus `api.app_origins` on a listener that requires the token (06 §3.6)."""
    extra = settings.app_origins if token_on else ()
    return tuple(dict.fromkeys((*settings.cors_origins, *extra)))


def create_app(
    settings: GatewaySettings | None = None,
    *,
    config_dir: Path | None = None,
    runs: Path | None = None,
    jobs: JobRunner | None = None,
    live: LiveBuffer | None = None,
    counters: ReceiverCounters | None = None,
    token_sha256: str | None = None,
    probe: ProviderProbe | None = None,
    watcher: bool | None = None,
    security: Security | None = None,
    converter: OtlpConverter | None = None,
) -> FastAPI:
    """The ASGI app; `settings` default to `config/gateway.yaml`, `runs` to core's runs root (the
    directory `run_case` writes, `config/core.yaml` paths.runs), `jobs` to a runner over that root;
    the app's shutdown closes that runner, given or its own (`JobRunner.close`).
    `live` is the OTLP receiver's buffer when `live.enabled` (06 §3.4) and `counters` its request
    counts; without a buffer the `/live/*` routes answer 503. `security` holds the devices, pairing
    codes, rate limits and audit log (`__main__` passes one over the data root); without it they
    live in memory, with `token_sha256` as a v1.0 token (`memory_security`). `probe` defaults to
    one over `config/llm.yaml` when `api.health_probe` is on; it first asks at start-up, in the
    background. The alert watcher (06 §3.4) runs from start-up to shutdown when there is a buffer
    and `watcher` is true, which it is by default exactly when `live.enabled`;
    `config/anomara.yaml` is loaded here, so a bad one stops start-up. `converter` is Infralume's
    OTLP converter for the telemetry import (06 §3.7), the receiver's own when live is on; without
    one `POST /imports` answers 503."""
    resolved = settings if settings is not None else load_settings(config_dir)
    llm = load_section_file(LLM_SECTION, config_dir=config_dir)
    health = build_health(resolved, llm, code_commit()[0])
    if probe is None and resolved.health_probe:
        probe = ProviderProbe(
            llm, timeout_s=resolved.health_probe_timeout_s, ttl_s=resolved.health_probe_ttl_s
        )
    root = runs if runs is not None else runs_root()
    runner = jobs if jobs is not None else JobRunner(root, config_dir=config_dir)
    session = LiveSession(resolved, runner, root)
    anomara = (
        load_config("anomara", config_dir=config_dir, dataset=LIVE_DATASET) if live is not None else None
    )
    windows = windows_from(load_config("core", config_dir=config_dir, dataset=LIVE_DATASET))
    infralume = load_section_file("infralume", config_dir=config_dir) if converter is not None else {}
    alerts = (
        AlertWatcher(
            live,
            session,
            resolved,
            anomara,
            converter_installed=lambda: counters is not None and counters.converter_installed,
        )
        if live is not None and (resolved.live_enabled if watcher is None else watcher)
        else None
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if probe is not None:
            probe.reachable()  # starts the first probe; never waits for it
        if alerts is not None:
            alerts.start()
        try:
            yield
        finally:
            if alerts is not None:
                alerts.stop()  # first, so it queues no run into a closed runner
            runner.close()  # kills a run in progress; queued jobs end failed (cancelled)
            guards.devices.flush(force=True)  # last-seen times since the last interval (#685)

    app = FastAPI(
        title="Veyltrace gateway", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    guards = security if security is not None else memory_security(resolved, token_sha256)
    add_guards(app, resolved, guards, config_dir)

    @app.get(HEALTH_PATH, response_model=Health)
    def get_health() -> Health:
        receiving = live is not None and live.receiving(resolved.live.receiving_s)
        return health_now(health, probe.reachable() if probe is not None else None, receiving, resolved)

    app.include_router(case_router(resolved, root), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(submit_router(resolved, root, runner), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(run_router(resolved, root, runner), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(search_router(resolved, root, runner), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(
        live_router(resolved, live, counters, root, runner, session=session, watcher=alerts, anomara=anomara),
        prefix=API_PREFIX,
        responses=ERRORS,
    )
    app.include_router(pairing_router(guards), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(
        import_router(resolved, root, runner, converter, infralume, windows),
        prefix=API_PREFIX,
        responses=ERRORS,
    )
    return app
