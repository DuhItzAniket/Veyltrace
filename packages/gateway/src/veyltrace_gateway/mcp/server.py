"""The MCP server object (06 §4): the three tools on the official MCP Python SDK (`MCPServer`).

Why typed parameters: the SDK turns each tool's signature into its input JSON Schema and validates
every call against it before the tool runs, so `ai_mode`, `fault_class` and `predicate` arrive as
members of the contract enums and ids match their patterns. `McpTools` then checks what a schema
cannot (known dataset, graph node, FaultLoom's `validate`). The tool bodies are blocking (they wait
for a run), so they run in a worker thread and the server keeps answering other requests. A
`ToolFailure` becomes an MCP tool error (`is_error`) whose text starts with its code.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, Final, Literal

import anyio.to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field

from veyltrace_contracts.models import FaultClass, Predicate
from veyltrace_gateway import __version__
from veyltrace_gateway.mcp.models import DiagnoseResult, ReceiptResult, VerifyResult
from veyltrace_gateway.mcp.tools import McpTools, ToolFailure

__all__ = ["SERVER_NAME", "ClaimInput", "create_server"]

SERVER_NAME: Final = "veyltrace"
_RUN_ID: Final = r"^[0-9a-f]{16}(-x[0-9a-f]{12})?$"
_BASE_RUN_ID: Final = r"^[0-9a-f]{16}$"
_CASE_ID: Final = r"^[0-9a-f]{12}$"
_SERVICE: Final = r"^[a-z0-9][a-z0-9.-]*$"
_DATASET: Final = r"^[a-z0-9][a-z0-9-]*$"
_INSTRUCTIONS: Final = (
    "Veyltrace diagnoses microservice incidents with deterministic, replayable checks. "
    "diagnose runs a case (dataset, case_id) or the live buffer (window_min) and returns the verdict. "
    "verify_hypothesis checks your own hypothesis (service, fault class, predicate claims) against a "
    "finished run: every claim is evaluated for every candidate, and the verifier decides. "
    "get_receipt returns a run's receipt and can replay it. Calls that run the pipeline can take minutes."
)

#: The SDK configures the root logger at this level (on stderr); INFO would echo every library's
#: progress lines (Drain3 during a run) next to Veyltrace's own structured logs.
_SDK_LOG_LEVEL: Final = "WARNING"

AIModeInput = Literal["off", "record", "replay"]


class ClaimInput(BaseModel):
    """One claim: a library predicate and its arguments after the subject (no `subject` key)."""

    model_config = ConfigDict(extra="forbid")

    predicate: Predicate
    args: dict[str, str | int | float | bool]


async def _call[T](fn: Callable[..., T], *args: Any) -> T:
    try:
        return await anyio.to_thread.run_sync(fn, *args)
    except ToolFailure as exc:
        raise ToolError(str(exc)) from None


def create_server(tools: McpTools) -> MCPServer:
    """The MCP server over `tools` (stdio or streamable HTTP is chosen when it runs)."""
    server: MCPServer = MCPServer(
        SERVER_NAME, version=__version__, instructions=_INSTRUCTIONS, log_level=_SDK_LOG_LEVEL
    )

    @server.tool(
        description=(
            "Diagnose one incident. Give either dataset and case_id (a known case) or window_min (the "
            "last minutes of the local gateway's live buffer; AI off only). ai_mode off is "
            "deterministic; record calls the local LLM; replay needs a finished record run. "
            "Returns the verdict status, root, conformal candidate set, confidence, asks, the "
            "checked card summary, verdict_hash and the receipt path."
        )
    )
    async def diagnose(
        dataset: Annotated[str | None, Field(pattern=_DATASET, max_length=64)] = None,
        case_id: Annotated[str | None, Field(pattern=_CASE_ID)] = None,
        window_min: Annotated[int | None, Field(ge=1)] = None,
        ai_mode: AIModeInput = "off",
    ) -> DiagnoseResult:
        return await _call(tools.diagnose, dataset, case_id, window_min, ai_mode)

    @server.tool(
        description=(
            "Check your hypothesis against a finished run (run_id from diagnose). Give the service "
            "you suspect (a graph node of that run), its fault class and 1 or more predicate claims "
            "from the predicate library with their arguments (no subject key: the subject is every "
            "candidate). The claims run for every claim-pass candidate and the verifier decides in a "
            "derived run; the source run is not changed. Returns whether your service entered the "
            "decision pool, its rank, v, trials, whether it is in the candidate set, and for each "
            "claim the candidates it holds for."
        )
    )
    async def verify_hypothesis(
        run_id: Annotated[str, Field(pattern=_BASE_RUN_ID)],
        service: Annotated[str, Field(pattern=_SERVICE, max_length=128)],
        fault_class: FaultClass,
        predicates: Annotated[list[ClaimInput], Field(min_length=1)],
    ) -> VerifyResult:
        items = [c.model_dump(mode="python") for c in predicates]
        return await _call(tools.verify_hypothesis, run_id, service, fault_class, items)

    @server.tool(
        description=(
            "Return the receipt of a finished run (a diagnose or verify_hypothesis run_id). With "
            "replay true, also run `veyltrace replay` on it and return its exit code (0 = the "
            "verdict reproduces)."
        )
    )
    async def get_receipt(
        run_id: Annotated[str, Field(pattern=_RUN_ID)],
        replay: bool = False,
    ) -> ReceiptResult:
        return await _call(tools.get_receipt, run_id, replay)

    return server
