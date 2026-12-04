# Handmade VeylLab packaged capture

Synthetic, written by hand in the layout `lab/package.py` writes under
`${VEYLTRACE_DATA}/veyllab/<dataset>/<capture_id>/` ([05 §9](../../../../../docs/05-fault-lab-and-dataset.md)):
`otlp/{traces,metrics,logs}.jsonl`, `events.jsonl`, `oracle_alert.json` and `capture.json`. No
captured data. The capture id is made up.

The OTLP lines are those of `../otlp/` plus what a real capture adds: a re-sent trace request and
metric request (exact repeats), a `frontendservice` resource (the `ob` alias to `frontend`) whose
gauge point shares a key with `frontend`'s, a log body holding the capture id, and a chaos event
the packager would already have dropped. `expected.json` holds the reviewed canonical rows and
manifest facts the `veyllab` adapter must return (01 §3.3); `tests/test_veyllab_adapter.py`
compares them. After a reviewed change to these files, delete `expected.json`, run the test once
locally (it rewrites the file; never in CI) and review the diff.
