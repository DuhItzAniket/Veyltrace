"""OTLP protobuf bodies (06 §3.3; G-proto): an `application/x-protobuf` request reaches the converter
as the same OTLP/JSON mapping as its `application/json` twin, and gets a protobuf response."""

from __future__ import annotations

import asyncio
import base64
import gzip
import json
from typing import Any

import pyarrow as pa
import pytest
from google.protobuf.json_format import ParseDict
from opentelemetry.proto.collector.logs.v1.logs_service_pb2 import ExportLogsServiceRequest
from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import (
    ExportTraceServiceRequest,
    ExportTraceServiceResponse,
)

from veyltrace_core.config import load_section_file
from veyltrace_core.testing import repo_root
from veyltrace_gateway import __main__ as cli
from veyltrace_gateway.buffer import LiveBuffer
from veyltrace_gateway.otlp import ReceiverCounters, create_otlp_app, decode_protobuf

CONFIG = repo_root() / "config"
T0 = 1_700_000_000_000_000_000
PROTOBUF = (b"content-type", b"application/x-protobuf")
JSON = (b"content-type", b"application/json")
_IDS = ("traceId", "spanId", "parentSpanId")


def _attr(key: str, value: str) -> dict[str, Any]:
    return {"key": key, "value": {"stringValue": value}}


def _resource(service: str) -> dict[str, Any]:
    return {"attributes": [_attr("service.name", service)]}


TRACES: dict[str, Any] = {
    "resourceSpans": [
        {
            "resource": _resource("frontend"),
            "scopeSpans": [{"spans": [
                {
                    "traceId": "0af7651916cd43dd8448eb211c80319c", "spanId": "b7ad6b7169203331",
                    "name": "GET /cart", "kind": 2, "startTimeUnixNano": str(T0),
                    "endTimeUnixNano": str(T0 + 5_000_000), "status": {"code": 2},
                    "attributes": [{"key": "http.response.status_code", "value": {"intValue": "500"}}],
                },
                {
                    "traceId": "0af7651916cd43dd8448eb211c80319c", "spanId": "00f067aa0ba902b7",
                    "parentSpanId": "b7ad6b7169203331", "name": "cart.Get", "kind": 3,
                    "startTimeUnixNano": str(T0 + 1_000_000), "endTimeUnixNano": str(T0 + 4_000_000),
                },
            ]}],
        },
        {
            "resource": _resource("cart"),
            "scopeSpans": [{"spans": [{
                "traceId": "0af7651916cd43dd8448eb211c80319c", "spanId": "1111111111111111",
                "parentSpanId": "00f067aa0ba902b7", "name": "Get", "kind": 2,
                "startTimeUnixNano": str(T0 + 1_500_000), "endTimeUnixNano": str(T0 + 3_500_000),
                "status": {"code": 1},
            }]}],
        },
    ]
}  # fmt: skip
METRICS: dict[str, Any] = {
    "resourceMetrics": [{
        "resource": _resource("cart"),
        "scopeMetrics": [{"metrics": [{
            "name": "container_cpu", "unit": "1",
            "gauge": {"dataPoints": [
                {"timeUnixNano": str(T0), "asDouble": 0.25},
                {"timeUnixNano": str(T0 + 15_000_000_000), "asDouble": 0.75},
            ]},
        }]}],
    }]
}  # fmt: skip
LOGS: dict[str, Any] = {
    "resourceLogs": [{
        "resource": _resource("cart"),
        "scopeLogs": [{"logRecords": [{
            "timeUnixNano": str(T0), "severityNumber": 17, "severityText": "ERROR",
            "body": {"stringValue": "redis timeout"},
            "traceId": "0af7651916cd43dd8448eb211c80319c", "spanId": "1111111111111111",
        }]}],
    }]
}  # fmt: skip
REQUESTS: dict[str, tuple[dict[str, Any], Any]] = {
    "traces": (TRACES, ExportTraceServiceRequest),
    "metrics": (METRICS, ExportMetricsServiceRequest),
    "logs": (LOGS, ExportLogsServiceRequest),
}


def _base64_ids(node: Any) -> Any:
    """The OTLP/JSON mapping with hex ids as protobuf JSON's base64, for ParseDict."""
    if isinstance(node, dict):
        return {
            k: base64.b64encode(bytes.fromhex(v)).decode() if k in _IDS else _base64_ids(v)
            for k, v in node.items()  # pyright: ignore[reportUnknownVariableType] (test JSON)
        }
    if isinstance(node, list):
        return [_base64_ids(v) for v in node]  # pyright: ignore[reportUnknownVariableType] (test JSON)
    return node


def _protobuf(signal: str) -> bytes:
    mapping, message = REQUESTS[signal]
    return ParseDict(_base64_ids(mapping), message()).SerializeToString()


def _call(app: Any, path: str, body: bytes, headers: list[tuple[bytes, bytes]]) -> tuple[int, str, bytes]:
    scope = {
        "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "POST", "scheme": "http",
        "path": path, "raw_path": path.encode(), "query_string": b"", "root_path": "", "headers": headers,
        "client": ("127.0.0.1", 50000), "server": ("127.0.0.1", 4319),
    }  # fmt: skip
    sent: list[dict[str, Any]] = []
    chunks = [{"type": "http.request", "body": body, "more_body": False}]

    async def receive() -> dict[str, Any]:
        return chunks.pop() if chunks else {"type": "http.disconnect"}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    media = dict(sent[0]["headers"]).get(b"content-type", b"").decode()
    return sent[0]["status"], media, b"".join(m.get("body", b"") for m in sent[1:])


def _receiver() -> tuple[Any, LiveBuffer, ReceiverCounters]:
    converter = cli.load_converter()
    assert converter is not None, "Infralume's converter (O-07) is installed in the workspace"
    buffer, counters = LiveBuffer(30, 512, 10**9), ReceiverCounters()
    settings = load_section_file("infralume", config_dir=CONFIG)
    return create_otlp_app(buffer, converter, settings, max_body_mb=1, counters=counters), buffer, counters


@pytest.mark.parametrize("signal", ["traces", "metrics", "logs"])
def test_a_protobuf_request_decodes_to_its_json_mapping(signal: str) -> None:
    assert decode_protobuf(signal, _protobuf(signal)) == REQUESTS[signal][0]


@pytest.mark.parametrize("signal", ["traces", "metrics", "logs"])
def test_protobuf_and_json_bodies_buffer_the_same_rows(signal: str) -> None:
    source = {"traces": "spans", "metrics": "metrics", "logs": "logs"}[signal]
    tables: list[pa.Table] = []
    for body, header in ((_protobuf(signal), PROTOBUF), (json.dumps(REQUESTS[signal][0]).encode(), JSON)):
        app, buffer, _ = _receiver()
        status, _, _ = _call(app, f"/v1/{signal}", body, [header])
        assert status == 200
        tables.append(pa.concat_tables(buffer.tables(source)))
    assert tables[0].num_rows > 0 and tables[0].equals(tables[1])


def test_a_protobuf_request_gets_a_protobuf_response() -> None:
    app, buffer, counters = _receiver()
    body = gzip.compress(_protobuf("traces"))
    status, media, raw = _call(app, "/v1/traces", body, [PROTOBUF, (b"content-encoding", b"gzip")])
    assert (status, media, raw) == (200, "application/x-protobuf", b"")  # full success: empty message
    assert _call(app, "/v1/traces", body, [PROTOBUF, (b"content-encoding", b"gzip")])[2] == b""  # retry
    assert (counters.accepted, counters.duplicate, buffer.stats().rows["spans"]) == (1, 1, 3)


def test_a_refused_protobuf_batch_is_a_protobuf_partial_success() -> None:
    converter = cli.load_converter()
    assert converter is not None
    buffer = LiveBuffer(30, 512, 1, wall=lambda: 0)  # a wall clock at 1970: every span is "future"
    settings = load_section_file("infralume", config_dir=CONFIG)
    app = create_otlp_app(buffer, converter, settings, max_body_mb=1)
    status, media, raw = _call(app, "/v1/traces", _protobuf("traces"), [PROTOBUF])
    partial = ExportTraceServiceResponse.FromString(raw).partial_success
    assert (status, media) == (200, "application/x-protobuf")
    assert (partial.rejected_spans, partial.error_message) == (3, "buffer: future")


def test_a_truncated_protobuf_body_is_400_and_counted() -> None:
    app, _, counters = _receiver()
    status, _, raw = _call(app, "/v1/traces", b"\x0a\x02\x0a", [PROTOBUF])
    assert status == 400 and json.loads(raw)["error"]["code"] == "malformed_body" and counters.rejected == 1
