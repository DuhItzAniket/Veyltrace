"""Engine entry point of Relentra (registered as `veyltrace.engines:relentra`).

With AI on, Relentra enabled and a non-empty slate, `relentra.mode` picks the mode: `brief` (the
default, `veyltrace_relentra.brief`) or `investigate` (the tool-loop ablation arm,
`veyltrace_relentra.investigate`). Otherwise no model is called and `stub` writes the honest
`skipped` outputs: AI disabled for this engine or an empty slate (08 §3.1 step 4). The signature
`run(ctx: RunContext) -> EngineResult` is fixed (AGENTS §5).
"""

from veyltrace_contracts import models
from veyltrace_core.context import EngineResult, RunContext
from veyltrace_relentra.brief import run_brief
from veyltrace_relentra.investigate import run_investigate
from veyltrace_relentra.stub import run_stub, settings_from


def run(ctx: RunContext) -> EngineResult:
    """Pipeline step 7."""
    if ctx.ai_mode != "off":
        settings = settings_from(ctx.config)
        slate = ctx.read_model("slate", models.Slate)
        if settings.enabled and slate.candidates:
            return run_brief(ctx) if settings.mode == "brief" else run_investigate(ctx)
    return run_stub(ctx)
