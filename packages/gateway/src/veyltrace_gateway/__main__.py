"""`uv run python -m veyltrace_gateway [--host H] [--port P] [--allow-lan] [--console-dist DIR]
[--fixtures [DIR]]`: serve the API and the built console (06 §2, §3.6); `python -m
veyltrace_gateway pair`: make a one-time pairing code and print it with its QR code;
`devices` lists, revokes and renames paired devices, `audit verify` checks the audit log
(`veyltrace_gateway.pair`). `--fixtures` serves the captured console responses instead of runs
(`veyltrace_gateway.fixtures`, 06 §5.5): read-only, with no job runner and no OTLP receiver.

Binds `api.host:api.port` from `config/gateway.yaml` (default 127.0.0.1:8000) and, with
`live.enabled`, the OTLP receiver on `live.otlp_host:live.otlp_port` (default 127.0.0.1:4319). A
non-loopback API listener (a non-loopback `--host`, or the second listener of `--lan-port`) is
refused before any socket is opened unless `--allow-lan` is given; it always speaks HTTPS, with
`api.tls_cert`/`api.tls_key` or a generated self-signed certificate (`veyltrace_gateway.listeners`),
and always needs a device token (`veyltrace_gateway.auth`). A non-loopback `live.otlp_host` is
always refused, because the receiver has no auth. Each refusal exits 4. With
`api.tls_cert`/`api.tls_key` the loopback listener speaks HTTPS too. The receiver runs in a daemon
thread, so Ctrl+C on the API server stops both. The receiver decodes OTLP through Infralume's converter
`veyltrace_infralume.otlp` (06 §3.3, O-07), imported at start-up; while it is not installed,
start-up logs `otlp_converter_missing` and the receiver answers 503. The same converter serves the
telemetry import (06 §3.7) whether live is on or not. At shutdown open requests (the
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

from veyltrace_core.config import data_root  # noqa: E402
from veyltrace_core.errors import ConfigError  # noqa: E402
from veyltrace_core.log import configure as configure_logging  # noqa: E402
from veyltrace_core.log import get_logger  # noqa: E402
from veyltrace_gateway.buffer import LiveBuffer  # noqa: E402
from veyltrace_gateway.listeners import ListenerPlan, plan_listeners  # noqa: E402
from veyltrace_gateway.otlp import Converts, OtlpConverter, ReceiverCounters  # noqa: E402
from veyltrace_gateway.settings import (  # noqa: E402
    GatewaySettings,
    check_bind,
    is_loopback,
    lan_listener,
    load_settings,
)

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
        epilog=(
            "Subcommands: `python -m veyltrace_gateway pair --help` (pairing code), `devices` (list, "
            "revoke and rename), `audit verify` (check the audit log's chain)."
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--host", help="bind address (default: gateway.api.host)")
    ap.add_argument("--port", type=int, help="port (default: gateway.api.port)")
    ap.add_argument(
        "--allow-lan",
        action="store_true",
        help="allow a non-loopback listener (HTTPS and device tokens only)",
    )
    ap.add_argument(
        "--lan-port",
        type=int,
        help="also serve other devices over HTTPS on gateway.api.lan_host:PORT (needs --allow-lan)",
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
        lan_port=args.lan_port if args.lan_port is not None else settings.lan_port,
        console_dist=str(Path(dist).expanduser().resolve()) if dist is not None else settings.console_dist,
    )


def main(argv: Sequence[str] | None = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)
    if raw[:1] in (["pair"], ["devices"], ["audit"]):
        from veyltrace_gateway.pair import main as pair_main

        return pair_main(raw)
    args = _parse(raw)
    configure_logging(level="info", fmt="text")  # the defaults of `veyltrace --log-level/--log-format`
    listener: socket.socket | None = None
    converter: OtlpConverter | None = None
    try:
        settings = with_overrides(load_settings(), args)
        check_bind(settings.host, allow_lan=args.allow_lan)
        lan = lan_listener(settings)
        if lan is not None:
            check_bind(lan[0], allow_lan=args.allow_lan)
            if settings.lan_port == settings.port and is_loopback(settings.host):
                raise ConfigError(f"--lan-port {settings.port} is also the API port")
        data = data_root()
        plan = plan_listeners(settings, data)
        if settings.live_enabled and args.fixtures is None:
            check_otlp_bind(settings.live.otlp_host)
            if settings.live.otlp_port in (settings.port, settings.lan_port):
                raise ConfigError(f"gateway.live.otlp_port {settings.live.otlp_port} is also the API port")
            converter = load_converter()
            listener = _bind(settings.live.otlp_host, settings.live.otlp_port)
        lan_socket = _bind_api(*plan.lan) if plan.lan is not None else None
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    from veyltrace_gateway.app import disk_security

    security = disk_security(settings, data, plan.info)
    _announce(plan, security)
    if args.fixtures is not None:
        return _serve_fixtures(settings, cast(str, args.fixtures), plan, lan_socket, security)
    import uvicorn

    from veyltrace_gateway.app import create_app

    buffer, counters = (
        _start_receiver(settings, listener, converter) if listener is not None else (None, None)
    )
    # The import needs the converter even with live off; with live on, the receiver's is reused.
    importer = converter if listener is not None else load_converter()
    try:
        app = create_app(settings, live=buffer, counters=counters, security=security, converter=importer)
    except ConfigError as exc:  # e.g. a malformed config/llm.yaml; the receiver thread is a daemon
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    if lan_socket is None:
        ssl = _ssl(plan.main_tls)
        uvicorn.run(
            app, host=settings.host, port=settings.port, timeout_graceful_shutdown=SHUTDOWN_GRACE_S,
            proxy_headers=False, **ssl,
        )  # fmt: skip
        return 0
    return serve_two(app, settings, plan, lan_socket)


def _ssl(tls: tuple[str, str] | None) -> dict[str, Any]:
    return {"ssl_certfile": tls[0], "ssl_keyfile": tls[1]} if tls is not None else {}


def _announce(plan: ListenerPlan, security: Any) -> None:
    """Say where devices connect, without any secret: the URL and the certificate fingerprint."""
    from veyltrace_gateway.tls import format_fingerprint

    if plan.created:
        security.audit.write("tls_certificate_created", reason="first non-loopback listener")
        print(
            "note: generated a self-signed TLS certificate for other devices; devices paired with an "
            "older certificate must pair again",
            file=sys.stderr,
        )
    if plan.info is not None:
        pin = format_fingerprint(plan.info.fingerprint) if plan.info.fingerprint else "none (public CA)"
        print(f"devices connect to {plan.info.url}; certificate SHA-256: {pin}", file=sys.stderr)
        if security.devices.empty():
            print(
                "no device is paired yet: run `python -m veyltrace_gateway pair` (or use the console's "
                "Devices page on this machine) to pair one",
                file=sys.stderr,
            )


def serve_two(app: Any, settings: GatewaySettings, plan: ListenerPlan, lan_socket: socket.socket) -> int:
    """Serve the loopback listener and the LAN listener from one process and one app: the LAN
    server tags its requests (`guard.ListenerTag`) and runs no lifespan of its own, so the job
    runner, probe and watcher start once. When either server stops, both stop."""
    import asyncio

    import uvicorn

    from veyltrace_gateway.guard import ListenerTag

    main = uvicorn.Server(
        uvicorn.Config(
            app, host=settings.host, port=settings.port, timeout_graceful_shutdown=SHUTDOWN_GRACE_S,
            proxy_headers=False, **_ssl(plan.main_tls),
        )
    )  # fmt: skip
    lan = uvicorn.Server(
        uvicorn.Config(
            ListenerTag(app, "lan"), lifespan="off", timeout_graceful_shutdown=SHUTDOWN_GRACE_S,
            proxy_headers=False, **_ssl(plan.lan_tls),
        )
    )  # fmt: skip

    async def both() -> int:
        tasks = [asyncio.create_task(main.serve()), asyncio.create_task(lan.serve(sockets=[lan_socket]))]
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        main.should_exit = lan.should_exit = True
        results = await asyncio.gather(*pending, return_exceptions=True)
        failures = [t.exception() for t in done if t.exception() is not None]
        failures += [r for r in results if isinstance(r, BaseException)]
        for failure in failures:  # e.g. a certificate the LAN server cannot load
            print(f"error: a listener stopped: {type(failure).__name__}: {failure}", file=sys.stderr)
        return 1 if failures else 0

    return asyncio.run(both())


def _bind_api(host: str, port: int) -> socket.socket:
    """Bind the LAN listener in the main thread, so a taken port is exit 4, not a dying server."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    try:
        return socket.create_server((host.strip("[]"), port), family=family)
    except OSError as exc:
        raise ConfigError(f"cannot listen for other devices on {host}:{port}: {exc}") from None


def _serve_fixtures(
    settings: GatewaySettings, raw: str, plan: ListenerPlan, lan_socket: socket.socket | None, security: Any
) -> int:
    """`--fixtures [DIR]`: the read-only fixture gateway; never starts jobs or the receiver."""
    import uvicorn

    from veyltrace_gateway.app import repo_path
    from veyltrace_gateway.fixtures import create_fixture_app

    directory = (
        Path(raw).expanduser().resolve() if raw != FIXTURES_DEFAULT else repo_path(settings.fixtures_dir)
    )
    try:
        app = create_fixture_app(replace(settings, live_enabled=False), directory, security=security)
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return int(exc.exit_code)
    if lan_socket is not None:
        return serve_two(app, settings, plan, lan_socket)
    uvicorn.run(app, host=settings.host, port=settings.port, proxy_headers=False, **_ssl(plan.main_tls))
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
        app, host=live.otlp_host, port=live.otlp_port, timeout_keep_alive=live.otlp_keep_alive_s,
        proxy_headers=False,
    )  # fmt: skip
    server = uvicorn.Server(config)
    threading.Thread(target=server.run, args=([listener],), name="veyltrace-otlp", daemon=True).start()
    return buffer, counters


if __name__ == "__main__":
    raise SystemExit(main())
