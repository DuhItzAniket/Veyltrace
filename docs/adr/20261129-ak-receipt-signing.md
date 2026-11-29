# Receipts are signed in the minisign format by a pure-Python Ed25519, with signing settings kept out of the lock

- **Status:** Accepted
- **Date:** 2026-11-29
- **Author:** Aniket Kumar (AK)
- **Deciders:** the lead
- **Consulted:** Explain (Causivra owns the receipt and `veyltrace replay`, 10 §3.8–§3.9); Reason (core config)
- **Issue / CCR:** #679 (items X-09s, X-09f, DI-10, DI-24). No CCR: no contract changes.
- **Supersedes:** none · **Superseded by:** none

## Context

[10 §3.8](../engines/10-causivra.md#38-receipt-assembly) step 6 calls for optional receipt signing: a minisign-compatible Ed25519 signature in `receipt.json.minisig`, the secret-key path from `VEYLTRACE_MINISIGN_SECRET_KEY`, and the tool or library chosen in an ADR. R2 of §3.9 verifies a present signature against `signing.public_key_path`, and a failed check is exit 3. Neither was built at v1.0.

Constraints:

- **Frozen results.** Benchmark results are frozen at tag `results-v1`. With default settings, every artefact of every case must stay byte-identical, `config.lock.json` included. `config_sha256` is the hash of the lock, and it enters `run_id` ([02 §4.1](../02-architecture.md#41-run-directory)). So a new key in the lock would change every new run's id and every verdict golden that records the config hash. That is the failure #450 hit (13 Causentra goldens).
- **No new compiled dependency.** No crypto library is in `uv.lock` (checked 2026-11-29: no `cryptography`, `pynacl` or `cffi`). The desktop app bundles the locked wheels (`uv export --frozen`), so an optional demo feature should not add a compiled wheel to every install.
- **The determinism lint.** Engine source may not import `secrets` or call `os.urandom` (tests/test_determinism_lint.py). Causivra may read the environment, for the signing key location only.
- **No minisign binary on the build laptop.** Interoperability can only be checked against the published format and the RFC test vectors.

## Decision drivers

- With defaults, outputs are byte-identical to `results-v1`, and receipts recorded before #679 still replay with exit 0.
- A third party can verify a receipt with the standard `minisign` tool, without installing Veyltrace.
- No change to `uv.lock`, and nothing to install for a feature that is off by default.
- The verifier, not the recorder, decides which public key it trusts.

## Considered options

1. **Signing keys in the lock (`causivra.signing.*` as ordinary config).** This is what 10 §4 implied.
2. **Signing keys as an environment subtree of `config/causivra.yaml`**, like `core.paths` and `fetch`: read from `config/`, never written to the lock.
3. **Environment variables only** (`VEYLTRACE_SIGNING=1`, `VEYLTRACE_MINISIGN_PUBLIC_KEY`).

For the signature primitive:

- **a.** `cryptography` (OpenSSL Ed25519).
- **b.** PyNaCl (libsodium).
- **c.** Pure-Python Ed25519 following RFC 8032 §6, plus the minisign file format on top of stdlib `hashlib` (SHA-512, BLAKE2b).

## Decision

We choose **2 with c**.

**Config.** `config/causivra.yaml` gains:

- `signing.enabled` (default `false`, demo only);
- `signing.public_key_path` (default `null`).

Core's `env_keys("causivra")` now returns `("fetch", "signing")`. The subtree reaches `ResolvedConfig.environment["causivra.signing"]` and never the lock. `--set causivra.signing.enabled=true` works like any other override, and the lock and `run_id` stay the same (`packages/core/tests/test_config.py::test_receipt_signing_is_environment`). A `signing` key in any other section is still an ordinary lock key.

**Signing** (step 10b, `veyltrace_causivra.receipt`):

- When enabled, step 10b signs the exact `receipt.json` bytes with the unencrypted minisign secret key named by `VEYLTRACE_MINISIGN_SECRET_KEY`, and writes `receipt.json.minisig`.
- The signature is prehashed: algorithm `ED`, Ed25519 over BLAKE2b-512, as minisign 0.11 does by default.
- The trusted comment is `file:receipt.json\thashed\trun_id:<run_id>`. It has no timestamp, so a signature is a deterministic function of the receipt and the key.
- The `.minisig` file was already outside `run_manifest.outputs` (`pipeline.EXCLUDED_OUTPUTS`) and is written after the receipt, so signing changes no hash.
- A missing or unusable key leaves the receipt unsigned. The step logs a warning and adds an `EngineResult` note (10 §6). Signing never blocks a diagnosis.
- Password-protected minisign keys (`kdf_alg = "Sc"`) are refused with a message. A pipeline step cannot prompt for a password, and putting a password in an environment variable is worse than an unencrypted key file kept outside the repository. Create a key with `minisign -G -W` or `scripts/explain/receipt_keygen.py`.

**Verification** (R2, `veyltrace_causivra.replay`):

| Case | Result |
|---|---|
| A `.minisig` and a public key are present | Verify the key id, the signature and the trusted-comment signature. A bad signature is exit 3; an unreadable public key is exit 4. |
| Signature present, no key configured | Report it and pass, as in v1.0. |
| No signature, key given with `--public-key` | Fail R2 with exit 3: the verifier asked for a signed receipt (final review of #679). |
| No signature otherwise | Report "unsigned" and pass. |

- The key comes from `--public-key PATH`. Otherwise it is the verifying machine's `causivra.signing.public_key_path`, read from `$VEYLTRACE_CONFIG_DIR` or `config/` above the current directory; a relative path is resolved against the directory that holds `config/`.
- This is the only key replay reads from `config/`. The analysis config always comes from the run's `config.lock.json`, which does not hold the signing subtree.

**Primitive.** `veyltrace_causivra.ed25519` is about 100 lines of RFC 8032 §6 arithmetic. It is tested against the RFC 8032 §7.1 vectors 1–3 and a Hypothesis sign/verify round trip. `veyltrace_causivra.signing` implements the minisign public-key, secret-key and signature file layouts, and a test spells out each layout byte by byte.

## Alternatives considered

| Option | Pros | Cons | Why not chosen |
|---|---|---|---|
| 1 keys in the lock | Simple, and it was the spec's wording | Changes `config_sha256` and `run_id` of every new run, so goldens and v1.0.0 run ids drift from `results-v1` (the #450 failure); an absolute public-key path is refused in the lock | Breaks the frozen-results rule |
| 3 environment variables only | No core change | Two more process-wide switches; the spec and the gateway/desktop config copy expect `config/causivra.yaml` keys | Less discoverable, and diverges from 10 §4 |
| a `cryptography` | Vetted and constant time | A compiled wheel in `uv.lock` and in every desktop bundle, for a demo feature that is off by default | Cost out of proportion; could replace c later behind the same `signing` API |
| b PyNaCl | libsodium, the same primitive minisign uses | Same cost as a | Same |

## Consequences

**Positive**

- With defaults, artefacts, locks and run ids are unchanged.
- A signed receipt can be checked with `minisign -Vm receipt.json -p veyltrace.pub`, and the format is documented.
- No dependency change.

**Negative / costs**

- The pure-Python signer is not constant time. Its threat model is a person signing their own receipts on their own laptop. That is stated in the module docstring and in 10 §5.
- Interoperability with the `minisign` binary was checked against the format description, not by running the binary (none on this laptop).
- Password-protected keys are not supported.
- Verification is cofactorless and does not reject small-order public keys (stated in `ed25519.py`). Together with the timing point above, this keeps signing out of any multi-user path: the gateway never signs or verifies receipts, and must not start to without a vetted library.
- **03 §12.2 changes wording, not shape.** The `sections` row now says the `signing` subtree of `causivra` is left out of the lock, like `core.paths` and every `fetch`. No v1.0 lock can hold it: `config/causivra.yaml` at `results-v1` has no `signing` key and overrides may only name existing keys, so no recorded run is affected. The one artefact that held it was the hand-written `contracts/examples/config_lock.example.json` (a dormant `{enabled: false, public_key_path: null}`), which `ResolvedConfig.from_lock` would now reject. The example drops the subtree (#679 review), and `packages/core/tests/test_config.py::test_contract_example_lock_rebuilds` keeps it loadable. No field, type or enum changed, so this is recorded here rather than as a Contract Change Request.

**Follow-ups**

- Run one round trip with the real `minisign` binary (sign here and verify there, and the reverse) on a machine that has it. Swap in a vetted library if a dependency PR is made for other reasons.

## Confirmation

These tests must pass:

- `packages/causivra/tests/test_signing.py`: RFC vectors, format layouts, tampering;
- `packages/causivra/tests/test_receipt.py`: signed and unsigned receipts byte-identical, signing outside the lock, missing key leaves the receipt unsigned;
- `packages/causivra/tests/test_replay.py`: R2 verified, exit 3, exit 4, the key taken from the verifier's config, and an unsigned receipt never reading that config;
- the determinism gate, unchanged.

## Evidence

- RFC 8032, *Edwards-Curve Digital Signature Algorithm (EdDSA)*, §5.1 (Ed25519), §6 (Python illustration), §7.1 (test vectors).
- minisign file formats as described by the minisign project documentation (jedisct1/minisign): public key `Ed‖keynum‖pk`, secret key `Ed‖kdf‖B2‖salt‖ops‖mem‖keynum‖sk‖chk`, signature `ED|Ed‖keynum‖sig` plus a global signature over `sig‖trusted comment`. Not checked against the binary here (see Negative).
- [verified_agents §Q7](../../research_notes/Veyltrace%20v2%20SOTA%20root%20cause%20analysis/verified_agents_local_llms.md#q7-provenance-and-receipts-recording-evidence-lineage-so-verdicts-can-be-audited): in-toto Statements and signing.
