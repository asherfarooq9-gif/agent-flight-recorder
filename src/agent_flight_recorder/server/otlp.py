"""Turn an OTLP/HTTP trace request into redacted, priced span records."""

import base64
import hashlib
import hmac
import json
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from google.protobuf import json_format
from google.protobuf.message import DecodeError
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status

from agent_flight_recorder import semconv
from agent_flight_recorder.server.pricing import PriceTable, Usage
from agent_flight_recorder.server.redact import redact_attributes, redact_text

PROTOBUF = "application/x-protobuf"
JSON = "application/json"
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
MAX_CLOCK_SKEW = timedelta(hours=1)
MAX_TOKENS = 1_000_000_000
MAX_EVENTS = 128


class InvalidPayload(ValueError):
    """The body is not a valid OTLP trace request."""


class UnsupportedContentType(ValueError):
    """The body is neither OTLP protobuf nor OTLP JSON."""


@dataclass(frozen=True, slots=True)
class SpanRecord:
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    operation: str | None
    start_time: datetime
    end_time: datetime
    is_error: bool
    status_message: str | None
    error_type: str | None
    service_name: str | None
    agent_name: str | None
    agent_version: str | None
    scenario_id: str | None
    trial: int | None
    score: float | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    cost_usd: Decimal | None
    price_version: str | None
    tool_name: str | None
    tool_signature: str | None
    attributes: dict[str, Any]
    events: list[dict[str, Any]]


def decode(body: bytes, content_type: str) -> ExportTraceServiceRequest:
    media_type = content_type.split(";")[0].strip().lower()
    if media_type == PROTOBUF:
        message = ExportTraceServiceRequest()
        try:
            message.ParseFromString(body)
        except DecodeError as error:
            raise InvalidPayload("body is not valid OTLP protobuf") from error
        return message
    if media_type == JSON:
        return _decode_json(body)
    raise UnsupportedContentType(f"use {PROTOBUF} or {JSON}")


def _decode_json(body: bytes) -> ExportTraceServiceRequest:
    try:
        payload = json.loads(body)
        for resource_spans in payload.get("resourceSpans", []):
            for scope_spans in resource_spans.get("scopeSpans", []):
                for span in scope_spans.get("spans", []):
                    for item in (span, *span.get("links", [])):
                        _hex_ids_to_base64(item)
        return json_format.ParseDict(
            payload, ExportTraceServiceRequest(), ignore_unknown_fields=True
        )
    except (ValueError, TypeError, AttributeError, RecursionError, json_format.ParseError) as error:
        raise InvalidPayload("body is not valid OTLP JSON") from error


def _hex_ids_to_base64(item: dict[str, Any]) -> None:
    """OTLP/JSON writes ids as hex; the protobuf JSON parser expects base64."""
    for key in ("traceId", "spanId", "parentSpanId"):
        if item.get(key):
            item[key] = base64.b64encode(bytes.fromhex(item[key])).decode()


def _python_value(value: AnyValue) -> Any:
    kind = value.WhichOneof("value")
    if kind is None:
        return None
    if kind == "array_value":
        return [_python_value(item) for item in value.array_value.values]
    if kind == "kvlist_value":
        return _python_dict(value.kvlist_value.values)
    if kind == "bytes_value":
        # Readable bytes are treated as text, because base64 would hide a secret from the rules.
        with suppress(UnicodeDecodeError):
            return value.bytes_value.decode()
        return base64.b64encode(value.bytes_value).decode()
    return getattr(value, kind)


def _python_dict(items: Any) -> dict[str, Any]:
    pairs: list[KeyValue] = list(items)
    return {item.key: _python_value(item.value) for item in pairs}


def _time(nanoseconds: int) -> datetime:
    return EPOCH + timedelta(microseconds=nanoseconds // 1000)


def _text(attributes: Mapping[str, Any], key: str) -> str | None:
    value = attributes.get(key)
    return value if isinstance(value, str) and value else None


def _count(attributes: Mapping[str, Any], key: str) -> int | None:
    value = attributes.get(key)
    is_valid = isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= MAX_TOKENS
    return value if is_valid else None


def _score(events: list[dict[str, Any]]) -> float | None:
    """The last evaluation result recorded on the span."""
    for event in reversed(events):
        value = event["attributes"].get(semconv.EVALUATION_SCORE)
        if event["name"] == semconv.EVALUATION_EVENT and isinstance(value, int | float):
            return float(value)
    return None


@dataclass(frozen=True, slots=True)
class Mapper:
    prices: PriceTable
    signature_key: bytes
    retention: timedelta

    def map(
        self, request: ExportTraceServiceRequest, now: datetime
    ) -> tuple[list[SpanRecord], list[str]]:
        """Return the usable spans and one reason per rejected span."""
        records: list[SpanRecord] = []
        rejected: list[str] = []
        for resource_spans in request.resource_spans:
            resource = redact_attributes(_python_dict(resource_spans.resource.attributes))
            service = _text(resource, "service.name")
            for scope_spans in resource_spans.scope_spans:
                for span in scope_spans.spans:
                    if reason := self._problem(span, now):
                        rejected.append(reason)
                    else:
                        records.append(self._record(span, service))
        return records, rejected

    def _problem(self, span: Span, now: datetime) -> str | None:
        if len(span.trace_id) != 16 or not any(span.trace_id):
            return "invalid trace_id"
        if len(span.span_id) != 8 or not any(span.span_id):
            return "invalid span_id"
        if span.end_time_unix_nano < span.start_time_unix_nano:
            return "span ends before it starts"
        if _time(span.start_time_unix_nano) < now - self.retention:
            return "span is older than the retention window"
        if _time(span.end_time_unix_nano) > now + MAX_CLOCK_SKEW:
            return "span is in the future"
        return None

    def _record(self, span: Span, service: str | None) -> SpanRecord:
        raw = _python_dict(span.attributes)
        attributes = redact_attributes(raw)
        events = [
            {
                "name": redact_text(event.name),
                "time": _time(event.time_unix_nano).isoformat(),
                "attributes": redact_attributes(_python_dict(event.attributes)),
            }
            for event in span.events[:MAX_EVENTS]
        ]
        start = _time(span.start_time_unix_nano)
        model, usage = self._model_usage(attributes)
        priced = self.prices.cost(model, usage, start) if model else None
        safe = redact_attributes({"name": span.name, "message": span.status.message})
        return SpanRecord(
            trace_id=span.trace_id.hex(),
            span_id=span.span_id.hex(),
            parent_span_id=span.parent_span_id.hex() or None,
            name=safe["name"],
            operation=_text(attributes, semconv.OPERATION),
            start_time=start,
            end_time=_time(span.end_time_unix_nano),
            is_error=span.status.code == Status.STATUS_CODE_ERROR,
            status_message=safe["message"] or None,
            error_type=_text(attributes, semconv.ERROR_TYPE),
            service_name=service,
            agent_name=_text(attributes, semconv.AGENT_NAME),
            agent_version=_text(attributes, semconv.AGENT_VERSION),
            scenario_id=_text(attributes, semconv.SCENARIO_ID),
            trial=_count(attributes, semconv.TRIAL),
            score=_score(events),
            model=model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cached_tokens=usage.cached_tokens,
            cost_usd=priced[0] if priced else None,
            price_version=priced[1] if priced else None,
            tool_name=_text(attributes, semconv.TOOL_NAME),
            tool_signature=self._signature(raw),
            attributes=attributes,
            events=events,
        )

    def _model_usage(self, attributes: Mapping[str, Any]) -> tuple[str | None, Usage]:
        name = _text(attributes, semconv.RESPONSE_MODEL) or _text(attributes, semconv.REQUEST_MODEL)
        provider = _text(attributes, semconv.PROVIDER) or "unknown"
        usage = Usage(
            input_tokens=_count(attributes, semconv.INPUT_TOKENS),
            output_tokens=_count(attributes, semconv.OUTPUT_TOKENS),
            cached_tokens=_count(attributes, semconv.CACHED_TOKENS),
        )
        return (f"{provider}/{name}" if name else None), usage

    def _signature(self, raw: Mapping[str, Any]) -> str | None:
        """Keyed hash of the original tool call, so loops are still visible after redaction.

        A plain hash of a phone number could be reversed by guessing; a keyed one cannot.
        """
        tool = _text(raw, semconv.TOOL_NAME)
        # The SDK sends its own fingerprint instead of the arguments when content capture is off.
        arguments = raw.get(semconv.TOOL_ARGUMENTS, raw.get(semconv.TOOL_FINGERPRINT))
        if tool is None or arguments is None:
            return None
        if isinstance(arguments, str):
            # Free-text arguments are not JSON and are compared as they are.
            with suppress(ValueError, RecursionError):
                arguments = json.loads(arguments)
        canonical = json.dumps([tool, arguments], sort_keys=True).encode()
        return hmac.new(self.signature_key, canonical, hashlib.sha256).hexdigest()
