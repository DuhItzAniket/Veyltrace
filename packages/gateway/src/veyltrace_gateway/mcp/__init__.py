"""The Veyltrace MCP server (06 §4; X-12): `python -m veyltrace_gateway.mcp`.

Three tools for other agents: `diagnose` (a case or the live buffer), `verify_hypothesis` (an
external hypothesis checked by FaultLoom's claim pass and Causentra in a derived run) and
`get_receipt` (a run's receipt, optionally replayed). The logic is in `tools`, the MCP wiring in
`server`, the live gateway client in `live_client` and the result shapes in `models`.

This module stays import-free, so `python -m veyltrace_gateway.mcp` can pin the BLAS threads in
`__main__` before anything imports numpy or pyarrow.
"""
