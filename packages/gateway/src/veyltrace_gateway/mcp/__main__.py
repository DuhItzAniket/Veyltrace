"""`uv run python -m veyltrace_gateway.mcp [--transport stdio|streamable-http] [--port P]`.

The MCP server (06 §4). stdio by default (`mcp.transport`): an agent such as Claude Code, Codex or
Cursor launches this command and talks over stdin/stdout, so nothing but the protocol may reach
stdout (Veyltrace logs go to stderr). `streamable-http` serves it at
`http://<mcp.http_host>:<mcp.http_port>/mcp` instead; the host must be loopback, because this
transport has no auth, and the SDK's DNS-rebinding guard accepts only the loopback names of
`api.allowed_hosts` (a forwarded name such as a tailnet one is the API's, which has a token).

Runs go to core's runs root (`config/core.yaml` paths.runs), the one the gateway serves, through a
job runner of this process, whose jobs run in child processes (`veyltrace_gateway.worker`) that log
in this server's JSON format; the runner is closed when the server stops, so no run outlives it.
`diagnose({window_min})` asks the gateway at `mcp.gateway_url`, which holds the live buffer. Exit
code 4 is a config error, as for the gateway.

The thread pins come first, as in `python -m veyltrace_gateway`: runs started here must match
`veyltrace diagnose` (core cli.py; M0 lead decision 2026-11-06 §2.12).
"""

from __future__ import annotations

import os

#: The same pins as core cli.py and the gateway's __main__.
THREAD_ENV = ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS")
for _var in THREAD_ENV:
    os.environ.setdefault(_var, "1")

import argparse  # noqa: E402  (after the thread pins on purpose)
import sys  # noqa: E402
from collections.abc import Sequence  # noqa: E402
from typing import Final  # noqa: E402

from mcp.server.transport_security import TransportSecuritySettings  # noqa: E402

from veyltrace_core.errors import ConfigError  # noqa: E402
from veyltrace_core.log import LogFormat, get_logger  # noqa: E402
from veyltrace_core.log import configure as configure_logging  # noqa: E402
from veyltrace_core.pipeline import runs_root  # noqa: E402
from veyltrace_gateway.jobs import JobRunner  # noqa: E402
from veyltrace_gateway.mcp.live_client import GatewayLive  # noqa: E402
from veyltrace_gateway.mcp.server import create_server  # noqa: E402
from veyltrace_gateway.mcp.tools import McpTools  # noqa: E402
from veyltrace_gateway.settings import MCP_TRANSPORTS, GatewaySettings, is_loopback, load_settings  # noqa: E402

_EXIT_CONFIG: Final = 4
_PATH: Final = "/mcp"
#: Log lines as JSON on stderr (core's default), the server's and its workers' alike.
_LOG_FORMAT: Final[LogFormat] = "json"
_LOG: Final = get_logger(__name__)


def _parse(argv: Sequence[str] | None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(
        prog="python -m veyltrace_gateway.mcp",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--transport", choices=MCP_TRANSPORTS, help="default: gateway.mcp.transport")
    ap.add_argument("--port", type=int, help="streamable HTTP port (default: gateway.mcp.http_port)")
    return ap.parse_args(argv)


def http_security(settings: GatewaySettings, port: int) -> TransportSecuritySettings:
    """The SDK's Host and Origin guard: the API's loopback names, on this port only. Forwarded
    (non-loopback) names are left out: this transport has no token, so it must stay on-box."""
    hosts = [f"{h}:{port}" for h in settings.allowed_hosts if is_loopback(h)]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=hosts,
        allowed_origins=[f"http://{h}" for h in hosts],
    )


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse(argv)
    configure_logging(fmt=_LOG_FORMAT)
    try:
        settings = load_settings()
        transport = args.transport or settings.mcp.transport
        port = args.port if args.port is not None else settings.mcp.http_port
        if not 0 < port < 65536:  # the TCP port range
            raise ConfigError(f"--port must be in 1..65535, got {port}")
        if not is_loopback(settings.mcp.http_host):  # settings check it too; never serve the LAN
            raise ConfigError(f"gateway.mcp.http_host {settings.mcp.http_host!r} is not loopback")
        root = runs_root()
    except ConfigError as exc:
        sys.stderr.write(f"config error: {exc}\n")
        return _EXIT_CONFIG
    runner = JobRunner(root, log_format=_LOG_FORMAT)
    tools = McpTools(
        settings,
        root,
        runner,
        GatewayLive(settings.mcp.gateway_url, timeout_s=settings.mcp.gateway_timeout_s),
    )
    server = create_server(tools)
    _LOG.info("mcp_start", transport=transport, runs_root=str(root))
    try:
        if transport == "stdio":
            server.run("stdio")
        else:
            server.run(
                "streamable-http",
                host=settings.mcp.http_host,
                port=port,
                streamable_http_path=_PATH,
                transport_security=http_security(settings, port),
            )
    finally:
        runner.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
