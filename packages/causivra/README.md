# veyltrace-causivra

Engine 10 of Veyltrace: turns a sealed verdict into an incident card and a receipt that anyone can re-check.

- Spec: [docs/engines/10-causivra.md](../../docs/engines/10-causivra.md)
- Card: title, status, root, candidate set, timeline, path, evidence table, why-not, asks, deterministic playbooks. With AI on, the LLM writes the prose with placeholders and the claim checker checks it. Template prose is used when AI is off or the checker rejects the prose twice.
- Receipt: an in-toto Statement v1 with the run manifest, `verdict_hash`, `card_hash` and the agent-trace head. A minisign signature is optional and off by default.
- Replay: `veyltrace replay <receipt.json>` checks the signature when there is one. It re-hashes the stored outputs of steps 0–4, `config.lock.json`, the calibration and the cassette, then re-runs steps 5–10a. With `--full` it also re-hashes the raw inputs and re-runs steps 0–4 from the raw data. Exit codes: 0 ok, 1 error, 2 verdict mismatch, 3 inputs changed, 4 config, 5 environment drift, 6 narrative only.

```sh
uv run veyltrace diagnose --dataset synth --case synth-01 --ai off
uv run veyltrace replay runs/synth/<case_id>/<run_id>/receipt.json
uv run veyltrace replay runs/synth/<case_id>/<run_id>/receipt.json --full
uv run python scripts/check.py --package causivra
```

## Status (v1.0.0)

Both sub-steps of step 10, and the replay command, belong to this package.

- **Card** (10a, `card.py`):
  - Title by status. Status, root, confidence and candidate set are copied from the verdict.
  - Evidence table from the leaders' trial atoms and the holding claim checks, labelled by `labels.<kind>`.
  - Timeline, rank-1 path, why-not per runner-up, asks, and deterministic playbooks (`playbooks.yaml`).
  - Summary prose. With AI on, LLM narration (`narrate.py`) goes through the placeholder parser and the claim checker C1–C8 (`checker.py`). Otherwise, or after two failed attempts, template prose (10 §3.5).
  - `card_hash`, and `card.md` rendered from `card.json` only.
  - Every sentence goes through the placeholder filler (`placeholders.py`) and the one number formatter (`fmt.py`).
- **Receipt** (10b, `receipt.py`):
  - Checks that `run_manifest.json` lists `verdict.json`, `card.json` and `card.md` with their current hashes, and that the card belongs to the verdict.
  - Verifies the agent-trace chain (head `null` when the trace is absent or empty), then writes the in-toto Statement as canonical JSON.
- **Signing** (10 §3.8 step 6, `signing.py`, `ed25519.py`; ADR [20261129-ak-receipt-signing](../../docs/adr/20261129-ak-receipt-signing.md)):
  - Off by default. With `causivra.signing.enabled`, 10b signs the receipt bytes into `receipt.json.minisig` (minisign format, prehashed Ed25519).
  - The secret key comes from the file named by `VEYLTRACE_MINISIGN_SECRET_KEY`.
  - The `signing` subtree never enters `config.lock.json` and the signature is outside every hash, so artefacts and run ids do not change.
  - A missing or unusable key leaves the receipt unsigned, with a warning.
  - Create a key pair with `uv run python scripts/explain/receipt_keygen.py <dir>` or `minisign -G -W`.
- **Replay** (`replay.py`, 10 §3.9):
  - R1–R9 with the fixed exit codes.
  - R2 verifies a signature with `--public-key` or `causivra.signing.public_key_path`: a bad signature is 3, an unreadable key 4, and a missing signature is 3 when `--public-key` is given.
  - `--full` re-runs steps 0–4 with Infralume's convert cache bypassed. It compares `case_manifest.inputs` and every regenerated step 0–4 output with the record: a difference is 3, or environment drift when R5 found drift. Steps 5–10a then run on the regenerated files.
  - On exit 6 the R8 detail lists the differing card fields, narrative (`summary`, `narrator`) apart from deterministic.
- **Config:** `config/causivra.yaml`:
  - `card.*`, `why_not.max`, `format.sig_digits`, `labels.<kind>`, `asks.<kind>`, `ask_phrases.<kind>`;
  - `checker.*`, `narration.*`;
  - `signing.*` (environment).

  The mandatory trial set comes from `causentra.mandatory`.
