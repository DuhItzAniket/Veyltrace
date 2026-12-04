"""The live OTLP/HTTP receiver (06 §3.3): `POST /v1/{traces,metrics,logs}` on its own listener.

Why a seam: the gateway does not parse telemetry semantics (06 §3.3). Each decoded request goes
to Infralume's converter `veyltrace_infralume.otlp` (O-07, Observe lane), which returns a
canonical-shape Arrow table, already normalised and scrubbed, plus its scrub counters. The
converter is passed in (`OtlpConverter`), so the real module drops in unchanged; without one the
receiver answers 503 and the Collector retries. The request shape is the OTLP protobuf-JSON
mapping, the same as one line of a lab capture's `otlp/*.jsonl` (proposed on #24).

Both OTLP/HTTP encodings are read. `application/json` is that mapping already. An
`application/x-protobuf` body is parsed with `opentelemetry-proto` (pinned to the SDK release,
06 §3.3) and turned into the same mapping by protobuf's JSON printer, with enums as numbers and
the three id fields (`traceId`, `spanId`, `parentSpanId`, which the printer writes as base64)
rewritten as the lowercase hex OTLP/JSON uses, so the converter sees one shape whatever the
encoding. A protobuf request gets a protobuf `Export*ServiceResponse` back, as OTLP/HTTP requires
(empty for full success); errors keep the 06 §3.1 JSON envelope, and OTLP clients act only on
their status code. Any other content type is 415 (OTLP/HTTP: an unsupported content type MUST
be 415). Gzip is accepted; the size limit applies before and after decompression. An
unreadable body is 400 (OTLP: not retried), and so is a request the converter rejects as an
`invalid_capture`. Any other converter failure is 500 `conversion_failed`: OTLP/HTTP clients do
not retry 500, so that batch is dropped, counted and logged. The converter is pure, so a retry
could not succeed, and a retried bad batch would hold the Collector's queue for its whole retry
budget (lead's review of #519). A batch the buffer refuses is acknowledged as an OTLP partial
success.
"""

# No `from __future__ import annotations`: FastAPI reads the route annotations at creation.
import base64
import binascii
import hashlib
import json
import zlib
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol, cast

import pyarrow as pa
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from google.protobuf.json_format import MessageToDict
from google.protobuf.message import DecodeError, Message
from opentelemetry.proto.collector.logs.v1 import logs_service_pb2
from opentelemetry.proto.collector.metrics.v1 import metrics_service_pb2
from opentelemetry.proto.collector.trace.v1 import trace_service_pb2
from starlette.concurrency import run_in_threadpool

from veyltrace_core.errors import CaseRejected
from veyltrace_core.log import get_logger
from veyltrace_gateway.buffer import BYTES_PER_MIB, AddResult, LiveBuffer
from veyltrace_gateway.errors import ApiError, add_error_handlers

__all__ = [
    "SIGNALS",
    "Converts",
    "OtlpConverter",
    "ReceiverCounters",
    "create_otlp_app",
    "decode_protobuf",
]

#: OTLP/HTTP path → buffer source, and the partial-success field naming what was rejected.
SIGNALS: Final = {"traces": "spans", "metrics": "metrics", "logs": "logs"}
_REJECTED: Final = {"traces": "rejectedSpans", "metrics": "rejectedDataPoints", "logs": "rejectedLogRecords"}
_JSON: Final = "application/json"
_PROTOBUF: Final = "application/x-protobuf"
#: OTLP/HTTP path → the protobuf request and response messages (opentelemetry-proto).
_REQUESTS: Final[dict[str, type[Message]]] = {
    "traces": trace_service_pb2.ExportTraceServiceRequest,
    "metrics": metrics_service_pb2.ExportMetricsServiceRequest,
    "logs": logs_service_pb2.ExportLogsServiceRequest,
}
_RESPONSES: Final[dict[str, type[Message]]] = {
    "traces": trace_service_pb2.ExportTraceServiceResponse,
    "metrics": metrics_service_pb2.ExportMetricsServiceResponse,
    "logs": logs_service_pb2.ExportLogsServiceResponse,
}
#: The protobuf `rejected_*` field of each partial success (`_REJECTED` holds the JSON names).
_REJECTED_FIELD: Final = {
    "traces": "rejected_spans", "metrics": "rejected_data_points", "logs": "rejected_log_records",
}  # fmt: skip
#: The bytes fields OTLP/JSON writes as hex where protobuf JSON writes base64 (spans, span links,
#: log records, exemplars).
_ID_KEYS: Final = frozenset({"traceId", "spanId", "parentSpanId"})
_GZIP_WBITS: Final = 16 + zlib.MAX_WBITS
_LOG: Final = get_logger(__name__)
Converts = Callable[[Mapping[str, Any], Mapping[str, Any]], tuple[pa.Table, Mapping[str, int]]]


class OtlpConverter(Protocol):
    """`veyltrace_infralume.otlp` (01 §3.9; interface proposed on #24): pure functions from one
    OTLP/JSON export request to a canonical table and the scrub counters. `settings` is the
    `infralume` section of `config/infralume.yaml`."""

    def spans(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]: ...

    def metrics(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]: ...

    def logs(
        self, request: Mapping[str, Any], settings: Mapping[str, Any]
    ) -> tuple[pa.Table, Mapping[str, int]]: ...


@dataclass
class ReceiverCounters:
    """Request outcomes since start (06 §3.3 "a counter"), scrub counters summed; rejections are
    logged too, and `/live/status` (#469) reports the counts."""

    accepted: int = 0
    duplicate: int = 0
    rejected: int = 0
    scrub: dict[str, int] = field(default_factory=lambda: {})
    converter_installed: bool = False


def _hex_ids(node: object) -> object:
    """`node` with every id field turned from base64 into lowercase hex (module docstring)."""
    if isinstance(node, dict):
        return {
            k: base64.b64decode(v, validate=True).hex()
            if k in _ID_KEYS and isinstance(v, str)
            else _hex_ids(v)
            for k, v in cast(dict[str, object], node).items()
        }
    if isinstance(node, list):
        return [_hex_ids(v) for v in cast(list[object], node)]
    return node


def decode_protobuf(signal: str, raw: bytes) -> dict[str, Any]:
    """One protobuf Export*ServiceRequest as its OTLP/JSON mapping; 400 when it does not parse."""
    message = _REQUESTS[signal]()
    try:
        message.ParseFromString(raw)
        return cast(dict[str, Any], _hex_ids(MessageToDict(message, use_integers_for_enums=True)))
    except (DecodeError, binascii.Error) as exc:
        raise ApiError(400, "malformed_body", f"bad protobuf body: {exc}") from None


def _protobuf_response(signal: str, rejected: int | None = None, message: str = "") -> Response:
    """The Export*ServiceResponse of a protobuf request: empty for full success."""
    response: Any = _RESPONSES[signal]()  # generated message classes: fields set by name
    if rejected is not None:
        setattr(response.partial_success, _REJECTED_FIELD[signal], rejected)
        response.partial_success.error_message = message
    return Response(response.SerializeToString(), media_type=_PROTOBUF)


async def _body(request: Request, limit: int) -> bytes:
    """The raw body, refused past `limit` while it streams in and again after gzip (413)."""
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise ApiError(413, "body_too_large", f"OTLP body exceeds {limit} bytes")
        chunks.append(chunk)
    raw = b"".join(chunks)
    encoding = request.headers.get("content-encoding", "identity").strip().lower()
    if encoding == "identity":
        return raw
    if encoding != "gzip":  # OTLP/HTTP defines only gzip
        raise ApiError(415, "unsupported_encoding", f"content-encoding {encoding!r}: send gzip or none")
    inflater = zlib.decompressobj(_GZIP_WBITS)
    try:
        data = inflater.decompress(raw, limit + 1)
    except zlib.error as exc:
        raise ApiError(400, "malformed_body", f"bad gzip body: {exc}") from None
    if len(data) > limit or inflater.unconsumed_tail:
        raise ApiError(413, "body_too_large", f"decompressed OTLP body exceeds {limit} bytes")
    if not inflater.eof or inflater.unused_data:
        raise ApiError(400, "malformed_body", "truncated or multi-member gzip body")
    return data


def create_otlp_app(
    buffer: LiveBuffer,
    converter: OtlpConverter | None,
    convert_settings: Mapping[str, Any],
    *,
    max_body_mb: int,
    counters: ReceiverCounters | None = None,
) -> FastAPI:
    """The receiver app; it shares `buffer` (and `counters`) with the API app."""
    app = FastAPI(title="Veyltrace OTLP receiver", docs_url=None, redoc_url=None, openapi_url=None)
    add_error_handlers(app)
    tally = counters if counters is not None else ReceiverCounters()
    tally.converter_installed = converter is not None
    limit = max_body_mb * BYTES_PER_MIB

    def ingest(
        convert: Converts, signal: str, raw: bytes, media: str
    ) -> tuple[AddResult, int, Mapping[str, int]]:
        """Decode, convert and buffer one body; runs in a worker thread, off the event loop."""
        if media == _PROTOBUF:
            decoded: object = decode_protobuf(signal, raw)
        else:
            try:
                decoded = json.loads(raw)
            except ValueError as exc:  # also bad UTF-8
                raise ApiError(400, "malformed_body", f"{type(exc).__name__}: {exc}") from None
        if not isinstance(decoded, dict):
            raise ApiError(400, "malformed_body", "expected a JSON object")
        try:
            table, scrub = convert(cast(dict[str, Any], decoded), convert_settings)
        except CaseRejected as exc:
            if exc.reason != "invalid_capture":
                raise
            raise ApiError(400, "invalid_capture", exc.detail or str(exc)) from None
        digest = hashlib.sha256(signal.encode() + b"\0" + raw).hexdigest()
        return buffer.add(SIGNALS[signal], table, digest), table.num_rows, scrub

    async def receive(signal: str, request: Request) -> Response:
        try:
            if converter is None:
                raise ApiError(
                    503, "converter_unavailable", "Infralume's OTLP converter is not installed yet"
                )
            media = request.headers.get("content-type", "").split(";")[0].strip().lower()
            if media not in (_PROTOBUF, _JSON):
                found = media or "no content type"
                raise ApiError(415, "unsupported_media_type", f"{found}: send {_PROTOBUF} or {_JSON}")
            functions: dict[str, Converts] = {
                "traces": converter.spans, "metrics": converter.metrics, "logs": converter.logs,
            }  # fmt: skip
            raw = await _body(request, limit)
            outcome, rows, scrub = await run_in_threadpool(ingest, functions[signal], signal, raw, media)
        except ApiError as exc:
            tally.rejected += 1
            _LOG.warning(
                "otlp_rejected", signal=signal, status=exc.status, code=exc.code, message=exc.message
            )
            raise
        except Exception as exc:  # a converter bug or a RecursionError: 500, the batch is dropped
            tally.rejected += 1
            _LOG.warning("otlp_failed", signal=signal, error=f"{type(exc).__name__}: {exc}")
            raise ApiError(500, "conversion_failed", f"{type(exc).__name__}: {exc}") from None
        protobuf = media == _PROTOBUF
        if outcome == "duplicate":
            tally.duplicate += 1
            return _protobuf_response(signal) if protobuf else JSONResponse({})
        tally.accepted += 1
        for key, count in scrub.items():
            tally.scrub[key] = tally.scrub.get(key, 0) + int(count)
        if outcome == "accepted":  # Export*ServiceResponse: full success
            return _protobuf_response(signal) if protobuf else JSONResponse({})
        # The buffer refused the batch (it logs and counts that): an OTLP partial success.
        if protobuf:
            return _protobuf_response(signal, rows, f"buffer: {outcome}")
        return JSONResponse(
            {"partialSuccess": {_REJECTED[signal]: str(rows), "errorMessage": f"buffer: {outcome}"}}
        )

    def route_for(signal: str) -> Callable[[Request], Awaitable[Response]]:
        async def route(request: Request) -> Response:
            return await receive(signal, request)

        return route

    for signal in SIGNALS:
        app.post(f"/v1/{signal}", name=f"otlp_{signal}")(route_for(signal))
    return app
