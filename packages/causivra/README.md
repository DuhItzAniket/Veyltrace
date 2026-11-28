# veyltrace-causivra

Engine 10 of Veyltrace: turns a sealed verdict into an incident card and a receipt that anyone can re-check.

- Spec: [docs/engines/10-causivra.md](../../docs/engines/10-causivra.md)
- Card: title, status, root, candidate set, timeline, path, evidence table, why-not, asks, deterministic playbooks. Prose is LLM-written with placeholders and a claim checker, or template prose when AI is off or the checker rejects it twice.
- Receipt: in-toto Statement v1 with the run manifest, `verdict_hash`, `card_hash` and the agent-trace head.
- Replay: `veyltrace replay <receipt.json>` re-hashes the stored outputs of steps 0–4, `config.lock.json`, calibration and cassette, re-runs pipeline steps 5–10a and exits 0 (ok), 1 (error), 2 (verdict mismatch), 3 (inputs changed), 4 (config), 5 (environment drift), 6 (narrative only).

```sh
uv run veyltrace diagnose --dataset synth --case synth-01 --ai off
uv run veyltrace replay runs/synth/<case_id>/<run_id>/receipt.json
uv run python scripts/check.py --package causivra
```

**What this release has.** Both steps are this package's.

- Card (10a, `card.py`): title by status; status, root, confidence and candidate set copied from the verdict; evidence table from the leaders' trial atoms and holding claim checks with `labels.<kind>`; timeline; rank-1 path; why-not per runner-up; asks; deterministic playbooks (`playbooks.yaml`); `card_hash`; `card.md` rendered from `card.json` only. Every sentence goes through the placeholder filler (`placeholders.py`) and one number formatter (`fmt.py`).
- Summary prose: with AI on (`record` or `replay`) and `narration.enabled`, LLM narration (`narrate.py`, at most two calls), each sentence checked by the claim checker (`checker.py`, rules C1–C8) before filling; a second failure, a provider error, the latency budget or a cassette miss gives template prose (`prose.py`, 10 §3.5), which is also the summary with AI off.
- Receipt (10b, `receipt.py`): checks that `run_manifest.json` lists `verdict.json`, `card.json` and `card.md` with their current hashes and that the card belongs to the verdict, verifies the agent-trace chain (head `null` when the trace is absent or empty) and writes the in-toto Statement as canonical JSON.
- Replay (`replay.py`, the `veyltrace.commands:replay` entry point; the gateway's replay route calls it too): runs checks R1–R8 of 10 §3.9 with the exit precedence of R9 and prints the report as canonical JSON; `--allow-env-drift` replays a receipt from another machine, `--report` and `--keep` save the report and the re-run directory.
- Not in this release: receipt signing (minisign; R2 only reports whether a `.minisig` file is present), `replay --full` (re-running steps 0–4; it exits 1), and the field-by-field card diff of a narrative-only mismatch (the report gives the two `card_hash` values).
- Config: `config/causivra.yaml` (`card.evidence_max`, `why_not.max`, `format.sig_digits`, `labels.<kind>`, `asks.<kind>`, the checker and `narration.*` keys); the mandatory trial set comes from `causentra.mandatory`.
