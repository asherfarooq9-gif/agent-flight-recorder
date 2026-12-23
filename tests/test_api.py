import gzip
import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
import pytest
from fastapi.testclient import TestClient
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse
from opentelemetry.proto.trace.v1.trace_pb2 import Span

from agent_flight_recorder.server import app
from agent_flight_recorder.server.app import create_app
from agent_flight_recorder.server.config import Settings
from agent_flight_recorder.server.db import maintain
from builders import agent_span, chat_span, key_values, request, span, tool_span
from conftest import INGEST_KEY, READ_KEY

PROTOBUF = "application/x-protobuf"
TRACE_1 = f"{1:032x}"


def send(client: TestClient, *spans, key: str = INGEST_KEY, **kwargs):  # type: ignore[no-untyped-def]
    headers = {
        "content-type": PROTOBUF,
        "authorization": f"Bearer {key}",
        **kwargs.pop("headers", {}),
    }
    body = kwargs.pop("content", request(*spans).SerializeToString())
    return client.post("/v1/traces", content=body, headers=headers)


def read(client: TestClient, path: str, key: str = READ_KEY, **params):  # type: ignore[no-untyped-def]
    return client.get(path, params=params, headers={"authorization": f"Bearer {key}"})


def full_run(trace: int = 1, **kwargs):  # type: ignore[no-untyped-def]
    return [
        agent_span(trace=trace, **kwargs),
        chat_span(2, trace=trace, offset_ms=1),
        tool_span(3, trace=trace, offset_ms=20),
        chat_span(4, trace=trace, offset_ms=40),
    ]


def test_a_run_is_stored_and_summarised(client: TestClient) -> None:
    response = send(client, *full_run(afr__scenario__id="s1", afr__trial=0, score=1.0))
    assert response.status_code == 200
    assert response.headers["content-type"] == PROTOBUF
    assert ExportTraceServiceResponse.FromString(response.content) == ExportTraceServiceResponse()

    [run] = read(client, "/api/runs").json()["items"]
    assert run["trace_id"] == TRACE_1
    assert (run["agent_name"], run["agent_version"], run["status"]) == ("bot", "v1", "ok")
    assert (run["model_calls"], run["tool_calls"], run["error_count"]) == (2, 1, 0)
    assert (run["input_tokens"], run["output_tokens"], run["duration_ms"]) == (200, 40, 100)
    assert run["cost_usd"] == pytest.approx(0.0012)
    assert run["score"] == 1.0

    detail = read(client, f"/api/runs/{TRACE_1}").json()
    assert [item["span_id"] for item in detail["spans"]] == [f"{i:016x}" for i in (1, 2, 3, 4)]
    assert detail["spans"][2]["offset_ms"] == 20
    assert detail["spans"][1]["price_version"] == "demo-2026-01"
    assert detail["findings"] == []


def test_a_resent_batch_changes_nothing(client: TestClient) -> None:
    send(client, *full_run())
    first = read(client, f"/api/runs/{TRACE_1}").json()
    assert send(client, *full_run()).status_code == 200
    assert read(client, f"/api/runs/{TRACE_1}").json() == first


def test_the_same_span_twice_in_one_batch_is_stored_once(client: TestClient) -> None:
    send(client, agent_span(), chat_span(2), chat_span(2))
    assert read(client, "/api/runs").json()["items"][0]["model_calls"] == 1


def test_a_run_is_incomplete_until_its_root_arrives(client: TestClient) -> None:
    send(client, chat_span(2, offset_ms=1))
    [run] = read(client, "/api/runs").json()["items"]
    assert (run["status"], run["agent_name"]) == ("incomplete", None)
    send(client, agent_span())
    [run] = read(client, "/api/runs").json()["items"]
    assert (run["status"], run["agent_name"], run["model_calls"]) == ("ok", "bot", 1)


def test_an_agent_inside_a_larger_trace_is_the_root(client: TestClient) -> None:
    send(client, agent_span(parent=99), chat_span(2))
    [run] = read(client, "/api/runs").json()["items"]
    assert (run["status"], run["agent_name"]) == ("ok", "bot")


def test_failed_agent_and_loop_are_visible(client: TestClient) -> None:
    loops = [tool_span(i, offset_ms=i, args='{"a":1}', failed=True) for i in range(2, 6)]
    send(client, agent_span(failed=True), *loops)
    detail = read(client, f"/api/runs/{TRACE_1}").json()
    assert detail["run"]["status"] == "error"
    assert detail["run"]["finding_count"] == 2
    assert {item["detector"] for item in detail["findings"]} == {"loop", "repeated_tool_error"}


def test_unpriced_model_makes_the_total_unknown_not_zero(client: TestClient) -> None:
    send(client, agent_span(), chat_span(2), chat_span(3, gen_ai__request__model="mystery"))
    [run] = read(client, "/api/runs").json()["items"]
    assert run["cost_usd"] is None
    assert run["unpriced_calls"] == 1


def test_secrets_never_reach_the_database(client: TestClient, clean_database: str) -> None:
    send(client, agent_span(), tool_span(2, args='{"email": "jane@example.com"}'))
    with psycopg.connect(clean_database) as connection:
        rows = connection.execute("SELECT s::text FROM spans s UNION SELECT r::text FROM runs r")
        assert "jane@example.com" not in str(rows.fetchall())


def test_partly_bad_batch_reports_what_was_rejected(client: TestClient) -> None:
    response = send(client, agent_span(), span(0))
    assert response.status_code == 200
    partial = ExportTraceServiceResponse.FromString(response.content).partial_success
    assert partial.rejected_spans == 1
    assert "invalid span_id" in partial.error_message


def test_gzip_and_json_are_accepted(client: TestClient) -> None:
    body = gzip.compress(request(agent_span()).SerializeToString())
    assert send(client, content=body, headers={"content-encoding": "gzip"}).status_code == 200
    response = send(client, content=b"{}", headers={"content-type": "application/json"})
    assert response.status_code == 200
    assert response.json() == {}


@pytest.mark.parametrize(
    ("content", "headers", "status"),
    [
        (b"x" * 200_001, {}, 413),
        (gzip.compress(b"x" * 5_000_000), {"content-encoding": "gzip"}, 413),
        (b"not gzip", {"content-encoding": "gzip"}, 400),
        (gzip.compress(b"abc" * 99)[:-9], {"content-encoding": "gzip"}, 400),
        (b"", {"content-encoding": "br"}, 415),
        (b"", {"content-type": "text/plain"}, 415),
        (b"\xff\xff", {}, 400),
    ],
    ids=["large", "bomb", "not-gzip", "cut-gzip", "brotli", "text", "garbage"],
)
def test_bad_bodies_are_refused(
    client: TestClient, content: bytes, headers: dict[str, str], status: int
) -> None:
    response = send(client, content=content, headers=headers)
    assert response.status_code == status
    if headers.get("content-type") != "text/plain":
        assert Status.FromString(response.content).message


def test_keys_are_separate_and_required(client: TestClient) -> None:
    assert send(client, agent_span(), key=READ_KEY).status_code == 401
    assert read(client, "/api/runs", key=INGEST_KEY).status_code == 401
    assert client.get("/api/runs").status_code == 401
    not_ascii = {"authorization": b"Bearer \xff\xfe"}
    assert client.get("/api/runs", headers=not_ascii).status_code == 401


def test_run_list_pages_without_gaps_and_filters(client: TestClient) -> None:
    for trace in range(1, 8):
        version = "v1" if trace % 2 else "v2"
        send(client, agent_span(trace=trace, version=version, offset_ms=trace // 3))
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = read(client, "/api/runs", **params).json()
        seen += [item["trace_id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert len(seen) == len(set(seen)) == 7
    filtered = read(client, "/api/runs", agent="bot", version="v2", status="ok").json()["items"]
    assert len(filtered) == 3
    assert read(client, "/api/runs", flagged=True).json()["items"] == []


def test_bad_queries_are_rejected(client: TestClient) -> None:
    assert read(client, "/api/runs", cursor="nope").status_code == 422
    assert read(client, "/api/runs", limit=0).status_code == 422
    assert read(client, "/api/runs", status="x").status_code == 422
    assert read(client, "/api/runs/xyz").status_code == 422
    assert read(client, f"/api/runs/{'a' * 32}").status_code == 404


def test_results_and_compare(client: TestClient) -> None:
    trace = 0
    for version, score in (("v1", 1.0), ("v2", 0.0)):
        for scenario in range(40):
            trace += 1
            run = full_run(
                trace, version=version, score=score, afr__scenario__id=f"s{scenario}", afr__trial=0
            )
            assert send(client, *run).status_code == 200
    versions = read(client, "/api/versions").json()["items"]
    assert [(v["agent_name"], v["agent_version"], v["runs"]) for v in versions] == [
        ("bot", "v2", 40),
        ("bot", "v1", 40),
    ]
    results = read(client, "/api/results", agent="bot", version="v2").json()["items"]
    assert len(results) == 40
    assert not any(item["is_success"] for item in results)

    params = {"agent": "bot", "baseline": "v1", "candidate": "v2"}
    report = read(client, "/api/compare", **params).json()
    assert report["verdict"] == "regression"
    assert report["metrics"][0]["name"] == "success_rate"
    params["candidate"] = "nope"
    assert read(client, "/api/compare", **params).status_code == 404


def test_only_the_latest_attempt_of_a_trial_counts(client: TestClient) -> None:
    common = {"afr__scenario__id": "s", "afr__trial": 0}
    send(client, agent_span(trace=1, score=0.0, **common))
    send(client, agent_span(trace=2, score=1.0, offset_ms=500, **common))
    [result] = read(client, "/api/results", agent="bot", version="v1").json()["items"]
    assert result["is_success"] is True


def test_parallel_batches_of_one_run_do_not_lose_counts(client: TestClient) -> None:
    batches = [[chat_span(i * 10 + j, offset_ms=i) for j in range(5)] for i in range(1, 9)]
    threads = [threading.Thread(target=send, args=(client, *batch)) for batch in batches]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    [run] = read(client, "/api/runs").json()["items"]
    assert run["model_calls"] == 40


def test_health_metrics_and_security_headers(client: TestClient) -> None:
    send(client, agent_span())
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").status_code == 200
    metrics = client.get("/metrics").text
    assert 'afr_spans_total{outcome="stored"}' in metrics
    assert client.get("/healthz").headers["x-content-type-options"] == "nosniff"


def test_database_outage_is_a_retryable_error(settings: Settings) -> None:
    broken = settings.model_copy(
        update={"database_url": "postgresql://x@127.0.0.1:1/x", "database_timeout_s": 0.3}
    )
    with TestClient(create_app(broken)) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503
        response = send(client, agent_span())
        assert response.status_code == 503
        assert response.headers["retry-after"]
        assert read(client, "/api/runs").status_code == 503


def test_overload_is_refused_with_a_retry_hint(settings: Settings) -> None:
    full = settings.model_copy(update={"max_concurrent_ingest": 0})
    with TestClient(create_app(full)) as client:
        response = send(client, agent_span())
        assert response.status_code == 503
        assert response.headers["retry-after"]


def test_old_days_are_dropped_and_recent_ones_kept(client: TestClient, clean_database: str) -> None:
    old = int(timedelta(days=3).total_seconds() * 1000)
    send(client, agent_span(trace=1, offset_ms=-old))
    send(client, agent_span(trace=2))
    now = datetime.now(UTC)
    with psycopg.connect(clean_database, autocommit=True) as connection:
        dropped = maintain(connection, now, timedelta(days=2))
    assert len(dropped) == 1
    assert [r["trace_id"] for r in read(client, "/api/runs").json()["items"]] == [f"{2:032x}"]


def test_settings_refuse_weak_or_shared_keys() -> None:
    base = {"database_url": "postgresql://x", "signature_key": "s" * 20}
    with pytest.raises(ValueError, match="at least 16"):
        Settings(ingest_key="short", read_key="r" * 20, **base)
    with pytest.raises(ValueError, match="differ"):
        Settings(ingest_key="r" * 20, read_key="r" * 20, **base)


@pytest.mark.parametrize(
    "text",
    [
        ' {"password":"hunter2"}',
        'args: {"password":"hunter2"}',
        "err {'password': 'hunter2'}",
        r"call({\"password\": \"hunter2\"})",
    ],
)
def test_named_secrets_in_any_text_field_never_reach_the_database(
    client: TestClient, clean_database: str, text: str
) -> None:
    event = Span.Event(name=text, attributes=key_values({"exception.message": text}))
    step = span(2, parent=1, name=text, events=[event], note=text, raw=text.encode())
    step.status.message = text
    assert send(client, agent_span(), step, tool_span(3, args=text)).status_code == 200
    with psycopg.connect(clean_database) as connection:
        stored = str(connection.execute("SELECT s::text FROM spans s").fetchall())
    assert "[SECRET]" in stored
    assert "hunter2" not in stored


def test_retention_leaves_no_spans_without_their_run(
    client: TestClient, clean_database: str
) -> None:
    now = datetime.now(UTC)
    midday = now.replace(hour=12, minute=0, second=0, microsecond=0) - timedelta(days=2)
    # Both runs ended on the cutoff day, one before and one after the exact cutoff time.
    for trace, hours in ((1, -2), (2, 2)):
        start = int((midday + timedelta(hours=hours)).timestamp()) * 10**9
        assert send(client, agent_span(trace=trace, start_ns=start)).status_code == 200
    with psycopg.connect(clean_database, autocommit=True) as connection:
        maintain(connection, midday + timedelta(days=2), timedelta(days=2))
        orphans = connection.execute(
            "SELECT count(*) FROM spans WHERE trace_id NOT IN (SELECT trace_id FROM runs)"
        ).fetchone()
    assert orphans == (0,)


def test_maintenance_survives_an_unexpected_error(
    settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[int] = []

    def flaky(*_: object) -> list[str]:
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("bug")
        return []

    monkeypatch.setattr(app, "maintain", flaky)
    monkeypatch.setattr(app, "MAINTENANCE_INTERVAL_S", 0.02)
    with TestClient(create_app(settings)) as client:
        deadline = time.monotonic() + 5
        while len(calls) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        text = client.get("/metrics").text
    assert len(calls) >= 3
    assert "afr_maintenance_failures_total 1.0" in text
    assert "afr_maintenance_last_success_timestamp_seconds 0.0" not in text


def test_compare_shows_its_policy_and_refuses_one_version_twice(client: TestClient) -> None:
    for trace, version in ((1, "v1"), (2, "v2")):
        send(client, *full_run(trace, version=version, afr__scenario__id="s", afr__trial=0))
    params = {"agent": "bot", "baseline": "v1", "candidate": "v2"}
    policy = read(client, "/api/compare", **params).json()["policy"]
    assert policy["success_margin"] == 0.10
    answer = read(client, "/api/compare", **{**params, "candidate": "v1"})
    assert answer.status_code == 422
