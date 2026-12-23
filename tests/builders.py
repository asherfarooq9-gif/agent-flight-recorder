"""Small helpers that build OTLP requests the way an OpenTelemetry exporter would."""

import time
from typing import Any

from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from opentelemetry.proto.common.v1.common_pb2 import AnyValue, ArrayValue, KeyValue, KeyValueList
from opentelemetry.proto.trace.v1.trace_pb2 import Span, Status

NOW_NS = time.time_ns() - 60 * 1_000_000_000
MS = 1_000_000


def any_value(value: Any) -> AnyValue:
    if isinstance(value, bool):
        return AnyValue(bool_value=value)
    if isinstance(value, int):
        return AnyValue(int_value=value)
    if isinstance(value, float):
        return AnyValue(double_value=value)
    if isinstance(value, bytes):
        return AnyValue(bytes_value=value)
    if isinstance(value, list):
        return AnyValue(array_value=ArrayValue(values=[any_value(item) for item in value]))
    if isinstance(value, dict):
        return AnyValue(kvlist_value=KeyValueList(values=key_values(value)))
    return AnyValue(string_value=value)


def key_values(attributes: dict[str, Any]) -> list[KeyValue]:
    return [KeyValue(key=key, value=any_value(value)) for key, value in attributes.items()]


def span(
    span_id: int,
    *,
    trace: int = 1,
    parent: int = 0,
    name: str = "step",
    offset_ms: int = 0,
    duration_ms: int = 10,
    failed: bool = False,
    start_ns: int = NOW_NS,
    events: list[Span.Event] | None = None,
    **attributes: Any,
) -> Span:
    """Attribute names use `__` for `.`, for example `gen_ai__tool__name="search"`."""
    start = start_ns + offset_ms * MS
    return Span(
        trace_id=trace.to_bytes(16, "big"),
        span_id=span_id.to_bytes(8, "big"),
        parent_span_id=parent.to_bytes(8, "big") if parent else b"",
        name=name,
        start_time_unix_nano=start,
        end_time_unix_nano=start + duration_ms * MS,
        status=Status(code=Status.STATUS_CODE_ERROR if failed else Status.STATUS_CODE_UNSET),
        attributes=key_values({key.replace("__", "."): v for key, v in attributes.items()}),
        events=events or [],
    )


def agent_span(span_id: int = 1, *, agent: str = "bot", version: str = "v1", **kwargs: Any) -> Span:
    score = kwargs.pop("score", None)
    events = []
    if score is not None:
        evaluation = {"gen_ai.evaluation.name": "task", "gen_ai.evaluation.score.value": score}
        events = [Span.Event(name="gen_ai.evaluation.result", attributes=key_values(evaluation))]
    return span(
        span_id,
        name=f"invoke_agent {agent}",
        events=events,
        gen_ai__operation__name="invoke_agent",
        gen_ai__agent__name=agent,
        gen_ai__agent__version=version,
        **{"duration_ms": 100, **kwargs},
    )


def chat_span(span_id: int, *, tokens: tuple[int, int] = (100, 20), **kwargs: Any) -> Span:
    return span(
        span_id,
        **{
            "parent": 1,
            "gen_ai__operation__name": "chat",
            "gen_ai__provider__name": "demo",
            "gen_ai__request__model": "planner-1",
            "gen_ai__usage__input_tokens": tokens[0],
            "gen_ai__usage__output_tokens": tokens[1],
            **kwargs,
        },
    )


def tool_span(span_id: int, *, tool: str = "lookup", args: str = "{}", **kwargs: Any) -> Span:
    return span(
        span_id,
        **{
            "parent": 1,
            "gen_ai__operation__name": "execute_tool",
            "gen_ai__tool__name": tool,
            "gen_ai__tool__call__arguments": args,
            **kwargs,
        },
    )


def request(*spans: Span) -> ExportTraceServiceRequest:
    message = ExportTraceServiceRequest()
    resource_spans = message.resource_spans.add()
    resource_spans.resource.attributes.extend(key_values({"service.name": "tests"}))
    resource_spans.scope_spans.add().spans.extend(spans)
    return message
