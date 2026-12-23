import asyncio
import json
from collections.abc import Sequence

import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from agent_flight_recorder import Recorder, semconv


@pytest.fixture
def exporter() -> InMemorySpanExporter:
    return InMemorySpanExporter()


@pytest.fixture
def recorder(exporter: InMemorySpanExporter) -> Recorder:
    return Recorder(agent_name="bot", agent_version="v1", exporter=exporter)


def by_name(recorder: Recorder, exporter: InMemorySpanExporter):  # type: ignore[no-untyped-def]
    recorder.flush()
    return {span.name: span for span in exporter.get_finished_spans()}


def test_a_run_nests_model_and_tool_calls(
    recorder: Recorder, exporter: InMemorySpanExporter
) -> None:
    @recorder.tool
    def add(a: int, b: int = 2) -> int:
        return a + b

    with recorder.run(scenario_id="s1", trial=4) as run:
        with recorder.model_call("demo", "planner-1") as call:
            call.usage(input_tokens=10, output_tokens=3, cached_tokens=4)
        assert add(1) == 3
        run.score(1.0)

    spans = by_name(recorder, exporter)
    agent, chat, tool = (
        spans["invoke_agent bot"],
        spans["chat planner-1"],
        spans["execute_tool add"],
    )
    assert chat.parent.span_id == tool.parent.span_id == agent.context.span_id
    assert agent.attributes["gen_ai.agent.version"] == "v1"
    assert (agent.attributes["afr.scenario.id"], agent.attributes["afr.trial"]) == ("s1", 4)
    assert agent.events[0].name == "gen_ai.evaluation.result"
    assert chat.attributes["gen_ai.usage.cache_read.input_tokens"] == 4
    assert json.loads(tool.attributes["gen_ai.tool.call.arguments"]) == {"a": 1, "b": 2}
    assert tool.attributes["gen_ai.tool.call.result"] == "3"


def test_errors_are_recorded_and_still_raised(
    recorder: Recorder, exporter: InMemorySpanExporter
) -> None:
    @recorder.tool
    def broken() -> None:
        raise TimeoutError("no answer")

    with recorder.run(), pytest.raises(TimeoutError):
        broken()
    spans = by_name(recorder, exporter)
    tool = spans["execute_tool broken"]
    assert tool.status.status_code is StatusCode.ERROR
    assert tool.attributes["error.type"] == "TimeoutError"
    assert spans["invoke_agent bot"].status.status_code is StatusCode.UNSET


def test_async_tools_are_recorded(recorder: Recorder, exporter: InMemorySpanExporter) -> None:
    @recorder.tool
    async def fetch(url: str) -> str:
        await asyncio.sleep(0)
        return url.upper()

    assert asyncio.run(fetch("a")) == "A"
    assert by_name(recorder, exporter)["execute_tool fetch"].attributes is not None


def test_content_capture_can_be_turned_off(exporter: InMemorySpanExporter) -> None:
    recorder = Recorder(
        agent_name="bot", agent_version="v1", exporter=exporter, capture_content=False
    )

    @recorder.tool
    def echo(text: str) -> str:
        return text

    echo("private")
    assert "private" not in str(by_name(recorder, exporter)["execute_tool echo"].attributes)


def test_arguments_that_are_not_json_do_not_break_the_tool(
    recorder: Recorder, exporter: InMemorySpanExporter
) -> None:
    @recorder.tool
    def show(thing: object) -> object:
        return thing

    thing = object()
    assert show(thing) is thing
    assert "object" in str(by_name(recorder, exporter)["execute_tool show"].attributes)


def test_missing_endpoint_is_a_clear_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("AFR_URL", raising=False)
    with pytest.raises(ValueError, match="AFR_URL"):
        Recorder(agent_name="bot", agent_version="v1")


class RefusingExporter(SpanExporter):
    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:  # noqa: ARG002
        return SpanExportResult.FAILURE


def test_spans_the_server_refused_are_counted_and_do_not_break_the_agent() -> None:
    recorder = Recorder(agent_name="bot", agent_version="v1", exporter=RefusingExporter())
    with recorder.run(), recorder.model_call("p", "m"):
        pass
    recorder.flush()
    assert recorder.lost_spans == 2


def test_without_content_equal_calls_still_share_a_fingerprint() -> None:
    def fingerprints() -> list[object]:
        exporter = InMemorySpanExporter()
        recorder = Recorder(
            agent_name="bot", agent_version="v1", exporter=exporter, capture_content=False
        )
        lookup = recorder.tool(lambda order: order)
        for order in ("A-1", "A-1", "A-2"):
            lookup(order)
        recorder.flush()
        spans = exporter.get_finished_spans()
        return [(item.attributes or {})[semconv.TOOL_FINGERPRINT] for item in spans]

    first, second, other = fingerprints()
    assert first == second != other
    # The key is random per recorder, so the value cannot be guessed from a list of orders.
    assert fingerprints()[0] != first
