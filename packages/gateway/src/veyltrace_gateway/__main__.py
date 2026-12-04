"""`uv run python -m veyltrace_gateway [--host H] [--port P] [--allow-lan] [--console-dist DIR]
[--fixtures [DIR]]`: serve the API and the built console (06 §2, §3.6); `python -m
veyltrace_gateway pair`: mint the bearer token and print the pairing URL, token and QR code
(`veyltrace_gateway.pair`). `--fixtures` serves the captured console responses instead of runs
(`veyltrace_gateway.fixtures`, 06 §5.5): read-only, with no job runner and no OTLP receiver.

Binds `api.host:api.port` from `config/gateway.yaml` (default 127.0.0.1:8000) and, with
`live.enabled`, the OTLP receiver on `live.otlp_host:live.otlp_port` (default 127.0.0.1:4319). A
non-loopback API host is refused before any socket is opened unless `--allow-lan` is given, and such a
bind (or `api.auth_required`) also needs a paired token; a non-loopback `live.otlp_host` is always
refused, because the receiver has no auth. Each refusal exits 4. With
`api.tls_cert`/`api.tls_key` the API speaks HTTPS. The receiver runs in a daemon thread, so Ctrl+C
on the API server stops both. The receiver decodes OTLP through Infralume's converter
`veyltrace_infralume.otlp` (06 §3.3, O-07), imported at start-up; while it is not installed,
start-up logs `otlp_converter_missing` and the receiver answers 503. At shutdown open requests (the
console's event streams) get `SHUTDOWN_GRACE_S` before uvicorn cuts them, so the app's shutdown
always runs: it closes the job runner, which kills a running analysis worker (06 §2, #685).

Thread pins come first, before anything imports numpy or pyarrow: BLAS/OpenMP thread counts change
float summation order, so runs the gateway starts must match `veyltrace diagnose` (core cli.py;
M0 lead decision 2026-11-06 §2.12). They use setdefault, so a caller's explicit value wins.
"""

from __future__ import annotations

import os

#: The same pins as core cli.py, checked by test_security.py.
THREAD_ENV = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
for _var in THREAD_ENV:
    os.environ.setdefault(_var, "1")

import argparse  # noqa: E402  (after the thread pins on purpose)
import importlib  # noqa: E402
import socket  # noqa: E402
import sys  # noqa: E402
import threading  # noqa: E402
from collections.abc import Mapping, Sequence  # noqa: E402
from dataclasses import replace  # noqa: E402
from pathlib import Path  # noqa: E402
from types import ModuleType  # noqa: E402
from typing import Any, Final, cast  # noqa: E402

import pyarrow as pa  # noqa: E402

from veyltrace_core.config import data_path  # noqa: E402
from veyltrace_core.errors import ConfigError  # noqa: E402
from veyltrace_core.log import configure as configure_logging  # noqa: E402
from veyltrace_core.log import get_logger  # noqa: E402
from veyltrace_gateway.auth import resolve_token  # noqa: E402
from veyltrace_gateway.buffer import LiveBuffer  # noqa: E402
from veyltrace_gateway.otlp import Converts, OtlpConverter, ReceiverCounters  # noqa: E402
from veyltrace_gateway.settings import GatewaySettings, check_bind, is_loopback, load_settings  # noqa: E402

#: Infralume's OTLP converter (06 §3.3; 01 §3.9; signatures settled on #24, O-07).
CONVERTER_MODULE: Final = "veyltrace_infralume.otlp"
_CONVERTER_FUNCTIONS: Final = ("spans", "metrics", "logs")
#: An import of the converter that fails on one of these names means O-07 is not installed.
_CONVERTER_PACKAGES: Final = ("veyltrace_infralume", CONVERTER_MODULE)
_LOG: Final = get_logger(__name__)
#: `--fixtures` without a directory: use `api.fixtures_dir`.
FIXTURES_DEFAULT: Final = ""
#: Seconds open requests get at shutdown before uvicorn cuts them (a priori: an event stream never
#: ends by itself, and without a bound the shutdown that cancels the running job never ran).
SHUTDOWN_GRACE_S: Final = 5


def check_otlp_bind(host: str) -> None:
    """The OTLP receiver has no auth (06 §3.6), so it binds loopback only, even with --allow-lan:
    otherwise anyone on the network could fill the live buffer and fire the alert watcher. Remote
    telemetry goes through an OpenTelemetry Collector on this machine that forwards to it."""
    if not is_loopback(host):
        msg = (
            f"gateway.live.otlp_host {host!r} is not loopback; the OTLP receiver has no auth, so run "
            "an OpenTelemetry Collector on this machine and let it forward to 127.0.0.1"
        )
        raise ConfigError(msg)


class _ModuleConverter:
    """The converter module's three functions as the receiver's `OtlpConverter` seam."""

    def __init__(self, module: ModuleType) -> None:
        missing = [n for n in _CONVERTER_FUNCTIONS if not callable(getattr(module, n, None))]
        if missing:
            raise ConfigError(
                f"{module.__name__} has no {', '.join(missing)}(request, settings) (06 §3.3, #24)"
            )
        self._spans = cast(Converts, module.spans)
        self._metrics = cast(Converts, module.metrics)
        self._logs = cast(Converts, module.logs)

    def spans(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]:
        return self._spans(request, settings)

    def metrics(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]:
        return self._metrics(request, settings)

    def logs(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]:
        return self._logs(request, settings)


def load_converter() -> OtlpConverter | None:
    """Infralume's converter, or None while O-07 is not installed (the receiver then answers 503).

    Only the converter module itself being absent means "not installed": a module it imports that
    is missing is a broken install, so that error stops start-up instead of turning into 503s.
    """
    try:
        module = importlib.import_module(CONVERTER_MODULE)
    except ModuleNotFoundError as exc:
        if exc.name not in _CONVERTER_PACKAGES:
            raise
        _LOG.warning(
            "otlp_converter_missing",
            module=CONVERTER_MODULE,
            effect="POST /v1/* answers 503; /api/v1/live/snapshot answers 503 converter_missing",
        )
        return None
    return _ModuleConverter(module)


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m veyltrace_gateway",
        description=__doc__,
        epilog="Subcommand: `python -m veyltrace_gateway pair --help`.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--host", help="bind address (default: gateway.api.host)")
    ap.add_argument("--port", type=int, help="port (default: gateway.api.port)")
    ap.add_argument(
        "--allow-lan", action="store_true", help="allow a non-loopback bind (needs a paired token)"
    )
    ap.add_argument("--console-dist", help="built console directory (default: gateway.api.console_dist)")
    ap.add_argument(
        "--fixtures",
        nargs="?",
        const=FIXTURES_DEFAULT,
        metavar="DIR",
        help="serve captured responses read-only (default DIR: gateway.api.fixtures_dir)",
    )
    return ap.parse_args(argv)


def with_overrides(settings: GatewaySettings, args: argparse.Namespace) -> GatewaySettings:
    """The settings after `--host`, `--port` and `--console-dist`."""
    dist = cast(str | None, args.console_dist)
    return replace(
        settings,
        host=args.host if args.host is not None else settings.host,
        port=args.port if args.port is not None else settings.port,
        console_dist=str(Path(dist).expanduser().resolve()) if dist is not None else settings.console_dist,
    )


def tls_files(settings: GatewaySettings) -> tuple[str, str] | None:
    """(cert, key) as absolute paths that exist, or None for plain HTTP; relative paths are under
    the data root, so a key never sits in the repo (AGENTS Never 6)."""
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


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] == ["pair"]:
        from veyltrace_gateway.pair import main as pair_main

        return pair_main(raw[1:])
    args = _parse(raw)
    configure_logging(level="info", fmt="text")  # the defaults of `veyltrace --log-level/--log-format`
    listener: socket.socket | None = None
    converter: OtlpConverter | None = None
    try:
        settings = with_overrides(load_settings(), args)
        check_bind(settings.host, allow_lan=args.allow_lan)
        token = resolve_token(settings)
        tls = tls_files(settings)
        if settings.live_enabled and args.fixtures is None:
            check_otlp_bind(settings.live.otlp_host)
            if settings.live.otlp_port == settings.port:
                raise ConfigError(f"gateway.live.otlp_port {settings.port} is also the API port")
            converter = load_converter()
            listener = _bind(settings.live.otlp_host, settings.live.otlp_port)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    if args.fixtures is not None:
        return _serve_fixtures(settings, cast(str, args.fixtures), token, tls)
    _warn_plain_http(settings, tls)
    import uvicorn

    from veyltrace_gateway.app import create_app

    buffer, counters = (
        _start_receiver(settings, listener, converter) if listener is not None else (None, None)
    )
    try:
        app = create_app(settings, token_sha256=token, live=buffer, counters=counters)
    except ConfigError as exc:  # e.g. a malformed config/llm.yaml; the receiver thread is a daemon
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    ssl: dict[str, Any] = {"ssl_certfile": tls[0], "ssl_keyfile": tls[1]} if tls is not None else {}
    uvicorn.run(
        app, host=settings.host, port=settings.port, timeout_graceful_shutdown=SHUTDOWN_GRACE_S, **ssl
    )
    return 0


def _warn_plain_http(settings: GatewaySettings, tls: tuple[str, str] | None) -> None:
    if not is_loopback(settings.host) and tls is None:
        print(
            f"warning: serving on {settings.host} over plain HTTP: the bearer token can be read on "
            "this network; use api.tls_cert/api.tls_key, `tailscale serve` or a reverse proxy (06 §3.6)",
            file=sys.stderr,
        )


def _serve_fixtures(
    settings: GatewaySettings, raw: str, token: str | None, tls: tuple[str, str] | None
) -> int:
    """`--fixtures [DIR]`: the read-only fixture gateway; never starts jobs or the receiver."""
    import uvicorn

    from veyltrace_gateway.app import repo_path
    from veyltrace_gateway.fixtures import create_fixture_app

    directory = (
        Path(raw).expanduser().resolve() if raw != FIXTURES_DEFAULT else repo_path(settings.fixtures_dir)
    )
    try:
        app = create_fixture_app(replace(settings, live_enabled=False), directory, token_sha256=token)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    _warn_plain_http(settings, tls)
    ssl: dict[str, Any] = {"ssl_certfile": tls[0], "ssl_keyfile": tls[1]} if tls is not None else {}
    uvicorn.run(app, host=settings.host, port=settings.port, **ssl)
    return 0


def _bind(host: str, port: int) -> socket.socket:
    """Bind in the main thread: a taken port must stop the CLI, not kill the receiver silently."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        return socket.create_server((host.strip("[]"), port), family=family)
    except OSError as exc:
        raise ConfigError(f"cannot listen for OTLP on {host}:{port}: {exc}") from None


def _start_receiver(
    settings: GatewaySettings, listener: socket.socket, converter: OtlpConverter | None
) -> tuple[LiveBuffer, ReceiverCounters]:
    """Serve the OTLP receiver on `listener` in a daemon thread; return its buffer and counters."""
    import uvicorn

    from veyltrace_core.config import load_section_file
    from veyltrace_gateway.otlp import create_otlp_app

    live = settings.live
    buffer = LiveBuffer(live.buffer_minutes, live.buffer_max_mb, live.future_tolerance_s)
    counters = ReceiverCounters()
    app = create_otlp_app(
        buffer,
        converter,
        load_section_file("infralume"),
        max_body_mb=live.max_body_mb,
        counters=counters,
    )
    config = uvicorn.Config(
        app, host=live.otlp_host, port=live.otlp_port, timeout_keep_alive=live.otlp_keep_alive_s
    )
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, args=([listener],), name="veyltrace-otlp", daemon=True).start()
    return buffer, counters


if __name__ == "__main__":
    raise SystemExit(main())
