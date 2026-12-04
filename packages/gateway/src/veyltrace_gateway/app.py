"""The gateway's FastAPI app (06 §2, §3): `GET /api/v1/health` (X-00) and the read-only artifact
routes of finished runs (X-04, `veyltrace_gateway.runs`), the built console on the same origin and
the request guards of 06 §3.6.

The gateway holds no analysis logic (package rule 1). Health is computed once, when the app is
created, from config and the code commit; only `ai.reachable` (and so `status` and `reason`) and
`live.receiving` change, from the LLM runtime probe's cached answer (`veyltrace_gateway.probe`,
refreshed in a background thread) and the live buffer. An unreachable runtime degrades `status`
only when the configured defaults need the model (`ai_needed`, #685): with AI off or replay it is
a `reason`, not a degraded gateway. A request handler never calls an LLM, waits on the network or
starts a run. The lifespan starts the probe and the alert watcher, and at shutdown stops the
watcher, then closes the job runner, which kills a run in progress (`JobRunner.close`).

Middleware, outermost first: the Host-header allowlist (loopback binds only), the Origin guard
(state-changing requests from another site), the console's static files, CORS, then the bearer
token (when auth is on). So a rebinding page is refused before anything else, a cross-site POST
cannot start a run on an open loopback gateway, the console loads without a token, and a 401 still
carries CORS headers the browser can read.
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
from veyltrace_gateway.auth import BearerAuth, HostAllowlist, OriginGuard
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.cases import case_router
from veyltrace_gateway.errors import add_error_handlers
from veyltrace_gateway.jobs import JobRunner
from veyltrace_gateway.live import live_router
from veyltrace_gateway.otlp import ReceiverCounters
from veyltrace_gateway.probe import ProviderProbe
from veyltrace_gateway.runs import run_router
from veyltrace_gateway.session import LiveSession
from veyltrace_gateway.settings import GatewaySettings, auth_needed, is_loopback, load_settings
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
    "health_now",
    "repo_path",
]

API_PREFIX: Final = "/api/v1"
HEALTH_PATH: Final = f"{API_PREFIX}/health"
LLM_SECTION: Final = "llm"
#: Every API route documents the 06 §3.1 error envelope, so OpenAPI shows the body actually sent;
#: 401 is the bearer-token refusal (§3.6), sent only while auth is on.
ERRORS: Final[dict[int | str, dict[str, Any]]] = {c: {"model": ErrorBody} for c in (401, 404, 409, 422, 503)}
#: Paths the console's static files never answer: the API and FastAPI's own schema route.
_OPENAPI_PATH: Final = "/openapi.json"
_NOT_STATIC: Final = ("/api", _OPENAPI_PATH)
#: Last-Event-ID is not CORS-safelisted: the console resends it on every `/live/events` connect
#: (`0` on the first, to list the session log), so a cross-origin console (phone app, Vite) needs it.
_CORS_HEADERS: Final = ["Authorization", "Content-Type", "Last-Event-ID"]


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


def add_guards(
    app: FastAPI, settings: GatewaySettings, token_sha256: str | None, config_dir: Path | None
) -> None:
    """The middleware of 06 §3.6 in the order of the module docstring, and the error envelope.
    Settings that need auth without a token are a ConfigError, so no entry point can serve a LAN
    bind unauthenticated."""
    if token_sha256 is None and auth_needed(settings):
        msg = f"the gateway on {settings.host!r} needs a bearer token (06 §3.6); none was given"
        raise ConfigError(msg)
    # add_middleware wraps from the inside out: the last one added runs first (module docstring).
    if token_sha256 is not None:
        app.add_middleware(
            BearerAuth,
            token_sha256=token_sha256,
            prefix="/api",
            exempt=frozenset({HEALTH_PATH}),
            also=frozenset({_OPENAPI_PATH}),
        )
    origins = cors_allowed(settings, token_sha256)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(origins),
        allow_methods=["GET", "POST"],
        allow_headers=_CORS_HEADERS,
    )
    dist = console_dist_path(settings, config_dir)
    if dist is not None:
        label = settings.console_dist or str(dist)
        app.add_middleware(ConsoleStatic, dist=dist, label=label, passthrough=_NOT_STATIC)
    app.add_middleware(OriginGuard, allowed=origins)
    if is_loopback(settings.host):
        app.add_middleware(HostAllowlist, allowed=settings.allowed_hosts)
    add_error_handlers(app)


def cors_allowed(settings: GatewaySettings, token_sha256: str | None) -> tuple[str, ...]:
    """`api.cors_origins`, plus `api.app_origins` while the bearer token is on (06 §3.6)."""
    extra = settings.app_origins if token_sha256 is not None else ()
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
) -> FastAPI:
    """The ASGI app; `settings` default to `config/gateway.yaml`, `runs` to core's runs root (the
    directory `run_case` writes, `config/core.yaml` paths.runs), `jobs` to a runner over that root;
    the app's shutdown closes that runner, given or its own (`JobRunner.close`).
    `live` is the OTLP receiver's buffer when `live.enabled` (06 §3.4) and `counters` its request
    counts; without a buffer the `/live/*` routes answer 503. `token_sha256` turns the bearer check
    on (`veyltrace_gateway.auth.resolve_token`); settings that need auth without one are a
    ConfigError (`add_guards`). `probe` defaults to one over `config/llm.yaml` when
    `api.health_probe` is on; it first asks at start-up, in the background. The alert watcher
    (06 §3.4) runs from start-up to shutdown when there is a buffer and `watcher` is true, which
    it is by default exactly when `live.enabled`; `config/anomara.yaml` is loaded here, so a bad
    one stops start-up."""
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

    app = FastAPI(
        title="Veyltrace gateway", version=__version__, docs_url=None, redoc_url=None, lifespan=lifespan
    )
    add_guards(app, resolved, token_sha256, config_dir)

    @app.get(HEALTH_PATH, response_model=Health)
    def get_health() -> Health:
        receiving = live is not None and live.receiving(resolved.live.receiving_s)
        return health_now(health, probe.reachable() if probe is not None else None, receiving, resolved)

    app.include_router(case_router(resolved, root), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(submit_router(resolved, root, runner), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(run_router(resolved, root, runner), prefix=API_PREFIX, responses=ERRORS)
    app.include_router(
        live_router(resolved, live, counters, root, runner, session=session, watcher=alerts, anomara=anomara),
        prefix=API_PREFIX,
        responses=ERRORS,
    )
    return app
