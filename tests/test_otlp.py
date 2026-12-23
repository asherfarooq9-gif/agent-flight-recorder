import json
from datetime import UTC, datetime, timedelta

import pytest
from google.protobuf import json_format

from agent_flight_recorder import semconv
from agent_flight_recorder.server.otlp import (
    InvalidPayload,
    Mapper,
    UnsupportedContentType,
    decode,
)
from agent_flight_recorder.server.pricing import PriceTable
from builders import agent_span, chat_span, request, span, tool_span

MAPPER = Mapper(PriceTable.load(None), signature_key=b"k" * 16, retention=timedelta(days=30))
NOW = datetime.now(UTC)


def mapped(*spans):  # type: ignore[no-untyped-def]
    return MAPPER.map(request(*spans), NOW)


def test_protobuf_and_json_bodies_decode_to_the_same_request() -> None:
    message = request(agent_span(), chat_span(2))
    as_json = json_format.MessageToDict(message)
    for item in as_json["resourceSpans"][0]["scopeSpans"][0]["spans"]:
        # OTLP/JSON carries ids as hex, unlike normal protobuf JSON, which uses base64.
        item["traceId"] = (1).to_bytes(16, "big").hex()
        item["spanId"] = (1 if "parentSpanId" not in item else 2).to_bytes(8, "big").hex()
        if "parentSpanId" in item:
            item["parentSpanId"] = (1).to_bytes(8, "big").hex()
    from_json = decode(json.dumps(as_json).encode(), "application/json; charset=utf-8")
    assert from_json == decode(message.SerializeToString(), "application/x-protobuf") == message


@pytest.mark.parametrize(
    ("body", "content_type"),
    [
        (b"\xff\xff\xff", "application/x-protobuf"),
        (b"{", "application/json"),
        (b"[]", "application/json"),
        (b'{"resourceSpans": 5}', "application/json"),
        (b'{"resourceSpans":[{"scopeSpans":[{"spans":[{"traceId":"zz"}]}]}]}', "application/json"),
        (b'{"resourceSpans":[{"scopeSpans":[{"spans":[{"traceId":7}]}]}]}', "application/json"),
        (b"[" * 100_000, "application/json"),
    ],
)
def test_malformed_bodies_are_rejected(body: bytes, content_type: str) -> None:
    with pytest.raises(InvalidPayload):
        decode(body, content_type)


def test_unknown_content_type_is_rejected() -> None:
    with pytest.raises(UnsupportedContentType):
        decode(b"", "text/plain")


def test_genai_fields_are_extracted() -> None:
    [agent, chat, tool], rejected = mapped(
        agent_span(version="v7", afr__scenario__id="refund-1", afr__trial=3, score=1.0),
        chat_span(2, tokens=(1000, 100), gen_ai__usage__cache_read__input_tokens=400),
        tool_span(3, tool="search", args='{"q": 1}', failed=True, error__type="timeout"),
    )
    assert rejected == []
    assert (agent.agent_name, agent.agent_version, agent.scenario_id) == ("bot", "v7", "refund-1")
    assert (agent.trial, agent.score, agent.service_name) == (3, 1.0, "tests")
    assert (chat.input_tokens, chat.output_tokens, chat.cached_tokens) == (1000, 100, 400)
    assert chat.model == "demo/planner-1"
    assert str(chat.cost_usd) == "0.00342"
    assert (tool.tool_name, tool.is_error, tool.error_type) == ("search", True, "timeout")
    assert tool.cost_usd is None


def test_agent_name_is_inherited_only_through_the_run_not_guessed() -> None:
    [chat], _ = mapped(chat_span(2))
    assert chat.agent_name is None


def test_signature_ignores_argument_order_but_not_values() -> None:
    spans, _ = mapped(
        tool_span(1, args='{"a": 1, "b": 2}'),
        tool_span(2, args='{"b": 2, "a": 1}'),
        tool_span(3, args='{"a": 1, "b": 3}'),
        tool_span(4, tool="other", args='{"a": 1, "b": 2}'),
    )
    signatures = [item.tool_signature for item in spans]
    assert signatures[0] == signatures[1]
    assert len(set(signatures)) == 3


def test_two_customers_who_redact_to_the_same_text_keep_different_signatures() -> None:
    spans, _ = mapped(
        tool_span(1, args='{"to": "ann@example.com"}'),
        tool_span(2, args='{"to": "bob@example.com"}'),
    )
    assert spans[0].attributes == spans[1].attributes
    assert spans[0].tool_signature != spans[1].tool_signature


def test_everything_stored_is_redacted() -> None:
    email = "jane@example.com"
    [item], _ = mapped(
        agent_span(agent=email, version=email, name_note=email, afr__scenario__id=email, score=1)
    )
    assert email not in repr(item)


def test_nonsense_token_counts_are_ignored() -> None:
    spans, _ = mapped(
        chat_span(2, gen_ai__usage__input_tokens=-5),
        chat_span(3, gen_ai__usage__input_tokens="12"),
        chat_span(4, gen_ai__usage__input_tokens=True),
        chat_span(5, gen_ai__usage__input_tokens=2**62),
    )
    assert [item.input_tokens for item in spans] == [None] * 4
    assert [item.cost_usd for item in spans] == [None] * 4


@pytest.mark.parametrize(
    "bad",
    [
        span(0),
        span(1, trace=0),
        span(1, duration_ms=-1),
        span(1, start_ns=0),
        span(1, offset_ms=2 * 86_400_000),
        span(1, offset_ms=-31 * 86_400_000),
    ],
    ids=["zero span id", "zero trace id", "ends early", "no start", "future", "too old"],
)
def test_invalid_spans_are_rejected_without_losing_the_good_ones(bad) -> None:  # type: ignore[no-untyped-def]
    records, rejected = mapped(bad, span(9))
    assert [item.span_id for item in records] == [f"{9:016x}"]
    assert len(rejected) == 1


def test_loops_stay_visible_when_the_sdk_sends_only_a_fingerprint() -> None:
    def signature(fingerprint: str) -> str | None:
        attributes = {semconv.TOOL_FINGERPRINT.replace(".", "__"): fingerprint}
        [item], _ = mapped(span(1, gen_ai__tool__name="lookup", **attributes))
        return item.tool_signature

    assert signature("a") is not None
    assert signature("a") == signature("a")
    assert signature("a") != signature("b")
