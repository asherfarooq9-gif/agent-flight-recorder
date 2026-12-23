"""Work out one run's totals, status and findings from its spans."""

from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any, NamedTuple

from agent_flight_recorder import semconv
from agent_flight_recorder.server.detectors import Budget, Step, detect


class SpanFacts(NamedTuple):
    """The span columns a summary needs, in the order `store` selects them."""

    trace_id: str
    span_id: str
    parent_span_id: str | None
    operation: str | None
    start_time: datetime
    end_time: datetime
    is_error: bool
    service_name: str | None
    agent_name: str | None
    agent_version: str | None
    scenario_id: str | None
    trial: int | None
    score: float | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost_usd: Decimal | None
    tool_name: str | None
    tool_signature: str | None


def _find_root(spans: Sequence[SpanFacts]) -> SpanFacts | None:
    """The run's top span, or None while it has not arrived.

    An agent called from inside a larger trace has a parent we never receive, so the first agent
    span with an unknown parent counts as the root too.
    """
    known = {span.span_id for span in spans}
    return next(
        (
            span
            for span in spans
            if span.parent_span_id is None
            or (span.operation == semconv.OP_AGENT and span.parent_span_id not in known)
        ),
        None,
    )


def summarise(spans: Sequence[SpanFacts], budget: Budget) -> dict[str, Any]:
    """`spans` are all spans of one trace, ordered by start time."""
    root = _find_root(spans)
    models = [span for span in spans if span.operation != semconv.OP_TOOL and span.model]
    model_calls = [span for span in models if span.operation != semconv.OP_AGENT]
    tools = [span for span in spans if span.operation == semconv.OP_TOOL]
    called = {span.span_id for span in (*model_calls, *tools)}
    unpriced = sum(span.cost_usd is None for span in model_calls)
    steps = [
        Step(
            span_id=span.span_id,
            tool_name=(span.tool_name or "unknown") if span.operation == semconv.OP_TOOL else None,
            tool_signature=span.tool_signature,
            failed=span.is_error,
            tokens=(span.input_tokens or 0) + (span.output_tokens or 0),
            cost_usd=span.cost_usd,
        )
        for span in spans
        if span.span_id in called
    ]
    findings = detect(steps, budget)
    first = min(span.start_time for span in spans)
    last = max(span.end_time for span in spans)
    duration = (root.end_time - root.start_time) if root else (last - first)
    status = "incomplete" if root is None else "error" if root.is_error else "ok"
    return {
        "trace_id": spans[0].trace_id,
        "service_name": spans[0].service_name,
        "agent_name": root.agent_name if root else None,
        "agent_version": root.agent_version if root else None,
        "scenario_id": root.scenario_id if root else None,
        "trial": root.trial if root else None,
        "score": root.score if root else None,
        "status": status,
        "duration_ms": duration.total_seconds() * 1000,
        "span_count": len(spans),
        "model_calls": len(model_calls),
        "tool_calls": len(tools),
        "error_count": sum(span.is_error for span in spans),
        "input_tokens": sum(span.input_tokens or 0 for span in model_calls),
        "output_tokens": sum(span.output_tokens or 0 for span in model_calls),
        "cost_usd": None
        if unpriced
        else str(sum((span.cost_usd or Decimal(0) for span in model_calls), Decimal(0))),
        "unpriced_calls": unpriced,
        "finding_count": len(findings),
        "findings": [
            {"detector": f.detector, "message": f.message, "span_ids": list(f.span_ids)}
            for f in findings
        ],
    }
