"""`investigate` mode (08 §3.3): a code-owned pick → probe → emit loop over read-only tools.

Why code owns the loop: small models act on the previous round's result too rarely and fall into
shallow loops, so code decides the state, offers one flat schema per state, runs the tools itself,
forces the emit turn after `investigate.max_tool_calls_per_hypothesis` probes or when one turn is
left, and stops on every budget. Each emitted proposal passes the brief-mode checks (enums, slot
mapping, FaultLoom `validate()`) and the same normalisation, so the output contract and the claim
pass are identical in both modes; only `cites` may also name tool calls (`tc:<seq>`).

Budgets use only recorded usage and latency, and tool results are pure functions of the run's
artifacts, so a replay makes every decision again identically (08 §5.1). This mode is an ablation
arm; `brief` stays the default.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from string import Template
from typing import Any, Final, cast

from veyltrace_contracts import models
from veyltrace_contracts.registry import CONTRACTS
from veyltrace_core import io
from veyltrace_core.canonical import canonical_json_str
from veyltrace_core.context import AIManifest, EngineResult, RunContext
from veyltrace_core.errors import ContractValidationError
from veyltrace_core.hashing import sha256_bytes, sha256_json
from veyltrace_faultloom.cards import evidence_cards
from veyltrace_faultloom.validation import read_domain
from veyltrace_llm.client import JsonReply, LLMClient
from veyltrace_llm.errors import ProviderError
from veyltrace_llm.providers import Provider
from veyltrace_llm.request import LLMRequest, Message
from veyltrace_llm.settings import settings_from as llm_settings
from veyltrace_relentra.brief import slate_order
from veyltrace_relentra.normalize import normalize_proposals
from veyltrace_relentra.prompt import estimate_tokens, package_file_sha256, read_package_file, system_brief
from veyltrace_relentra.reply import CheckedProposal, check_proposal
from veyltrace_relentra.schema import CaseEnums, build_enums
from veyltrace_relentra.settings import InvestigateSettings, investigate_settings, sampler_params
from veyltrace_relentra.sql import VIEWS, SqlTool
from veyltrace_relentra.tools import ToolOutcome, load_tool_data, run_tool
from veyltrace_relentra.trace import Budget, Trace
from veyltrace_relentra.turns import (
    Emit,
    Pick,
    Stop,
    ToolRequest,
    check_pick,
    check_probe,
    emit_schema,
    pick_schema,
    probe_schema,
)

__all__ = ["MODE", "PURPOSE_EMIT", "PURPOSE_PICK", "PURPOSE_PROBE", "TEMPLATES", "run_investigate"]

ENGINE: Final = "relentra"
MODE: Final = "investigate"
#: Cassette purposes, one per state (08 §5.2).
PURPOSE_PICK: Final = "relentra.investigate.pick"
PURPOSE_PROBE: Final = "relentra.investigate.probe"
PURPOSE_EMIT: Final = "relentra.investigate.emit"
#: The templates this mode reads, besides the system brief (08 §3.5).
TEMPLATES: Final[tuple[str, ...]] = (
    "prompts/system.md",
    "prompts/investigate_pick.md",
    "prompts/investigate_probe.md",
    "prompts/investigate_emit.md",
)
_NONE: Final = "(none)"
#: The fewest turns a hypothesis needs: its pick and its emit (08 §3.3).
_HYPOTHESIS_TURNS: Final = 2


@dataclass(frozen=True)
class _Files:
    system: str
    pick: Template
    probe: Template
    emit: Template
    brief: str
    hashes: tuple[tuple[str, str], ...]


def _load_files(system: str, dataset: str, nodes: Sequence[str], settings: InvestigateSettings) -> _Files:
    read, brief = system_brief(system, dataset, nodes, settings.brief)
    names = (*TEMPLATES, *read)
    return _Files(
        system=read_package_file(TEMPLATES[0]),
        pick=Template(read_package_file(TEMPLATES[1])),
        probe=Template(read_package_file(TEMPLATES[2])),
        emit=Template(read_package_file(TEMPLATES[3])),
        brief=brief,
        hashes=tuple((name, package_file_sha256(name)) for name in names),
    )


@dataclass(frozen=True)
class _Result:
    """One tool call of the current hypothesis, as the next prompts show it."""

    cite: str
    outcome: ToolOutcome

    def render(self) -> str:
        return f"{self.cite} {self.outcome.summary}\n{self.outcome.text}"


@dataclass
class _Hypothesis:
    service: str
    fault_class: str
    results: list[_Result] = field(default_factory=lambda: [])
    probes: int = 0

    @property
    def line(self) -> str:
        return f"service={self.service} fault_class={self.fault_class}"

    @property
    def cites(self) -> tuple[str, ...]:
        return tuple(r.cite for r in self.results)


def _emitted(proposals: Sequence[CheckedProposal]) -> str:
    lines = [f"- {p.service} fault_class={p.fault_class} claims={len(p.claims)}" for p in proposals]
    return "\n".join(lines) or _NONE


class _Run:
    """One investigate run: the client, the budget, the trace and the outputs collected so far."""

    def __init__(self, ctx: RunContext, provider: Provider | None) -> None:
        self.settings = investigate_settings(ctx.config)
        shared = self.settings.brief
        manifest = ctx.read_model("case_manifest", models.CaseManifest)
        self.slate = ctx.read_model("slate", models.Slate)
        if self.slate.case_id != manifest.case_id:
            msg = f"slate is for case {self.slate.case_id}, case_manifest for {manifest.case_id}"
            raise ContractValidationError("slate", msg)
        self.ctx, self.case_id = ctx, manifest.case_id
        self.domain = read_domain(ctx)
        self.llm = llm_settings(ctx.config.section("llm"))
        self.client = LLMClient(
            self.llm, ctx.ai_mode, ctx.cassette_dir, provider=provider, force_record=ctx.force_record
        )
        nodes = sorted(self.domain.nodes)
        self.files = _load_files(manifest.system, ctx.dataset, nodes, self.settings)
        self.params = sampler_params(self.settings.sampler, manifest.case_id)
        order = slate_order(self.slate, manifest.case_id, shared)
        self.deck = evidence_cards(self.slate, shared.cards_k, ctx=ctx, order=order)
        atoms = [a["atom_id"] for card in self.deck.candidates for a in card["atoms"]]
        self.enums: CaseEnums = build_enums(self.domain.nodes, self.domain.signals, atoms, shared)
        self.data = load_tool_data(ctx)
        self.sql = SqlTool(ctx, self.slate, ctx.read_model("onsets", models.Onsets), self.settings.tools.sql)
        self.limit = min(
            shared.max_prompt_tokens, self.settings.max_context_tokens - self.settings.sampler.max_tokens
        )
        self.budget = Budget()
        self.emitted: list[CheckedProposal] = []
        self.schemas: dict[str, set[str]] = {}
        self.tool_calls = 0

    # --- prompts -------------------------------------------------------------------------------

    def _messages(self, template: Template, schema: dict[str, Any], **fields: str) -> tuple[Message, ...]:
        user = template.substitute(
            brief=self.files.brief,
            deck=self.deck.text.rstrip("\n"),
            emitted=_emitted(self.emitted),
            schema=_schema_text(schema),
            **fields,
        )
        return Message("system", self.files.system), Message("user", user)

    def _fit(
        self, render: Callable[[Sequence[_Result]], tuple[Message, ...]], results: Sequence[_Result]
    ) -> tuple[Message, ...] | None:
        """The messages with as many of the newest tool results as fit, or None (08 §3.3: the
        oldest tool result of the current hypothesis is dropped first)."""
        shown = list(results)
        while True:
            messages = render(shown)
            if estimate_tokens(messages, self.settings.brief.chars_per_token) <= self.limit:
                return messages
            if not shown:
                return None
            shown.pop(0)

    # --- calls ---------------------------------------------------------------------------------

    def exhausted(self) -> str | None:
        """The budget state that stops the loop before the next call, if any (08 §4)."""
        if self.budget.turns >= self.settings.max_turns:
            return "budget_turns"
        if self.budget.tokens >= self.settings.max_tokens_total:
            return "budget_tokens"
        if self.budget.wall_ms >= self.settings.max_wall_ms:
            return "budget_wall"
        return None

    def call(
        self, trace: Trace, purpose: str, messages: Sequence[Message], schema: dict[str, Any]
    ) -> JsonReply | None:
        """One constrained call; None after a provider error (recorded, never retried)."""
        self.schemas.setdefault(purpose, set()).add(sha256_json(schema))
        key = LLMRequest(purpose, self.llm.model, tuple(messages), self.params, schema).key
        try:
            reply = self.client.call_json(purpose, messages, schema, self.params)
        except ProviderError as exc:
            self.budget.add(exc.completion)
            trace.call(key, sha256_json({"kind": exc.error.kind, "message": exc.error.message}))
            trace.state("provider_error")
            return None
        self.budget.add(reply.completion)
        trace.call(key, sha256_bytes((reply.completion.content or "").encode("utf-8")))
        return reply

    # --- states --------------------------------------------------------------------------------

    def pick(self, trace: Trace, remaining: Sequence[str]) -> Pick | Stop | str | None:
        """A pick turn: the choice, None to retry after an invalid reply, or a final status."""
        schema = pick_schema(remaining, self.enums)
        messages = self._fit(lambda _: self._messages(self.files.pick, schema), ())
        if messages is None:
            trace.state("budget_context")
            return "budget_exhausted"
        trace.state("pick")
        reply = self.call(trace, PURPOSE_PICK, messages, schema)
        if reply is None:
            return "failed"
        choice = None if reply.parse_error is not None else check_pick(reply.value, remaining, self.enums)
        if not isinstance(choice, Pick | Stop):
            trace.state("validation_failed")
            return None
        return choice

    def _probe_messages(
        self, hypothesis: _Hypothesis, schema: dict[str, Any], shown: Sequence[_Result]
    ) -> tuple[Message, ...]:
        left = str(self.settings.max_tool_calls - hypothesis.probes)
        return self._messages(
            self.files.probe,
            schema,
            hypothesis=hypothesis.line,
            results="\n\n".join(r.render() for r in shown) or _NONE,
            views=", ".join(VIEWS),
            left=left,
        )

    def probe(self, trace: Trace, hypothesis: _Hypothesis) -> bool | str:
        """A probe turn: True to emit next, False to probe again, or a final status."""
        schema = probe_schema(self.enums)
        messages = self._fit(
            lambda shown: self._probe_messages(hypothesis, schema, shown), hypothesis.results
        )
        if messages is None:
            trace.state("budget_context")
            return "budget_exhausted"
        trace.state("probe")
        reply = self.call(trace, PURPOSE_PROBE, messages, schema)
        if reply is None:
            return "failed"
        request = None if reply.parse_error is not None else check_probe(reply.value)
        if isinstance(request, Emit):
            return True
        hypothesis.probes += 1  # an invalid reply uses up a probe, so the loop always ends
        if not isinstance(request, ToolRequest):
            trace.state("validation_failed")
            return False
        if request.tool == "sql":
            outcome = self.sql.run(request.args["query"])
        else:
            outcome = run_tool(request.tool, request.args, self.data, self.settings.tools)
        seq = trace.tool(outcome.tool, outcome.args, outcome.result_sha256, outcome.summary)
        hypothesis.results.append(_Result(f"tc:{seq}", outcome))
        self.tool_calls += 1
        return False

    def emit(self, trace: Trace, hypothesis: _Hypothesis) -> str | None:
        """An emit turn; the proposal is kept when anything of it is valid. None or a final status."""
        enums = replace(self.enums, atom_ids=tuple(sorted({*self.enums.atom_ids, *hypothesis.cites})))
        schema = emit_schema(enums, hypothesis.service, self.settings.brief)

        def render(shown: Sequence[_Result]) -> tuple[Message, ...]:
            results = "\n\n".join(r.render() for r in shown) or _NONE
            return self._messages(self.files.emit, schema, hypothesis=hypothesis.line, results=results)

        messages = self._fit(render, hypothesis.results)
        if messages is None:
            trace.state("budget_context")
            return "budget_exhausted"
        trace.state("emit")
        reply = self.call(trace, PURPOSE_EMIT, messages, schema)
        if reply is None:
            return "failed"
        if reply.parse_error is not None:
            trace.state("validation_failed")
            return None
        value: object = reply.value
        item = cast("Mapping[str, Any]", value) if isinstance(value, Mapping) else None
        service = None if item is None else item.get("service")
        if service is not None and service != hypothesis.service:
            trace.state("validation_failed")
            trace.state("drop_proposal", f"proposal: service {service!r} is not the picked one")
            return None
        proposal, problems, drops = check_proposal(
            reply.value, "proposal", enums, self.domain, self.settings.brief
        )
        trace.state("validation_failed" if problems else "validated")
        for drop in drops:
            trace.state(drop.kind, drop.detail)
        if proposal is not None:
            self.emitted.append(proposal)
        return None

    def hypothesis(self, trace: Trace, hypothesis: _Hypothesis) -> str | None:
        """Probe, then emit one hypothesis; a final status when a budget or error ends the run."""
        emit_now = False
        while True:
            hit = self.exhausted()
            if hit is not None:
                trace.state(hit)  # the unfinished hypothesis is dropped (08 §3.3)
                return "budget_exhausted"
            one_left = self.settings.max_turns - self.budget.turns == 1
            if emit_now or hypothesis.probes >= self.settings.max_tool_calls or one_left:
                return self.emit(trace, hypothesis)
            step = self.probe(trace, hypothesis)
            if isinstance(step, str):
                return step
            emit_now = step

    def loop(self, trace: Trace) -> str:
        """The whole state machine; returns the `proposals.status`."""
        picked: list[str] = []
        while True:
            remaining = [n for n in self.enums.nodes if n not in picked]
            if len(picked) >= self.settings.brief.max_hypotheses or not remaining:
                return "complete"
            hit = self.exhausted()
            if hit is None and self.settings.max_turns - self.budget.turns < _HYPOTHESIS_TURNS:
                hit = "budget_turns"  # a pick now could not be followed by its emit
            if hit is not None:
                trace.state(hit)
                return "budget_exhausted"
            choice = self.pick(trace, remaining)
            if isinstance(choice, str):
                return choice
            if isinstance(choice, Stop):
                trace.state("stop")
                return "complete"
            if choice is None:
                continue
            picked.append(choice.service)
            final = self.hypothesis(trace, _Hypothesis(choice.service, choice.fault_class))
            if final is not None:
                return final

    def manifest(self) -> AIManifest:
        schemas = tuple(
            (purpose, sha256_json(sorted(hashes))) for purpose, hashes in sorted(self.schemas.items())
        )
        return AIManifest(
            provider=self.llm.provider,
            model=self.llm.model.name,
            gguf_sha256=self.llm.model.gguf_sha256,
            prompts=self.files.hashes,
            schemas=schemas,
        )


def _schema_text(schema: dict[str, Any]) -> str:
    return canonical_json_str(schema)


def run_investigate(ctx: RunContext, provider: Provider | None = None) -> EngineResult:
    """Pipeline step 7 in `investigate` mode; `provider` replaces the configured one in tests."""
    run = _Run(ctx, provider)
    with io.JsonlWriter("agent_trace", ctx.run_dir) as writer, run.sql:
        trace = Trace(writer)
        trace.state("start")
        trace.state("cards_built")
        status = run.loop(trace)
        trace.state("failed" if status == "failed" else "done")
    # A provider error ends the run as `failed` with no proposals, as in brief mode (08 §6).
    proposals = [] if status == "failed" else normalize_proposals(run.emitted, run.settings.brief)
    document = {
        "schema_version": CONTRACTS["proposals"].version,
        "case_id": run.case_id,
        "status": status,
        "mode": MODE,
        "model": {
            "provider": run.llm.provider,
            "name": run.llm.model.name,
            "gguf_sha256": run.llm.model.gguf_sha256,
            "params": run.params,
        },
        "budget_used": run.budget.as_json(),
        "proposals": proposals,
        "asks": [],
    }
    outputs = (("proposals", ctx.write("proposals", document)), ("agent_trace", writer.close()))
    return EngineResult(
        engine=ENGINE,
        status="degraded" if status == "failed" else "ok",
        outputs=outputs,
        metrics={"proposals": len(proposals), "turns": run.budget.turns, "tool_calls": run.tool_calls},
        notes=(f"investigate mode: {status}",),
        ai_manifest=run.manifest(),
    )
