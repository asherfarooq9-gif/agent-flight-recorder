"""Runs the real server, the demo agent and the gate together, the way CI uses them."""

import json
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import httpx
import pytest
import uvicorn

from agent_flight_recorder.cli import main
from agent_flight_recorder.demo.agent import SCENARIOS
from agent_flight_recorder.server.app import create_app
from agent_flight_recorder.server.config import Settings
from conftest import INGEST_KEY, READ_KEY


@pytest.fixture
def server(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = uvicorn.Config(
        create_app(settings.model_copy(update={"max_body_bytes": 4_000_000})),
        port=port,
        log_level="warning",
    )
    running = uvicorn.Server(config)
    thread = threading.Thread(target=running.run)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    monkeypatch.setenv("AFR_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("AFR_INGEST_KEY", INGEST_KEY)
    monkeypatch.setenv("AFR_READ_KEY", READ_KEY)
    yield f"http://127.0.0.1:{port}"
    running.should_exit = True
    thread.join()


def gate(candidate: str, *extra: str) -> int:
    return main(
        ["gate", "--agent", "support-desk", "--baseline", "1.0.0", "--candidate", candidate, *extra]
    )


def test_worse_version_is_blocked_and_equivalent_version_passes(
    server: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for version in ("1.0.0", "1.1.0", "2.0.0"):
        assert main(["demo-suite", "--agent-version", version, "--trials", "5"]) == 0

    out = tmp_path / "gate.json"
    assert gate("1.1.0", "--json", str(out)) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["verdict"] == "pass"
    capsys.readouterr()
    assert gate("2.0.0") == 1
    printed = capsys.readouterr().out
    assert "REGRESSION" in printed
    assert "success_rate" in printed

    headers = {"authorization": f"Bearer {READ_KEY}"}
    params = {"version": "2.0.0", "flagged": True, "limit": 200}
    flagged = httpx.get(f"{server}/api/runs", params=params, headers=headers).json()["items"]
    assert flagged


def test_gate_blocks_when_there_is_nothing_to_compare(server: str) -> None:
    assert server
    assert gate("9.9.9") == 2


def test_gate_blocks_when_the_recorder_is_unreachable(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AFR_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("AFR_READ_KEY", READ_KEY)
    monkeypatch.setattr("agent_flight_recorder.cli.RETRY_DELAY_S", 0)
    assert gate("1.1.0") == 3
    assert "cannot reach" in capsys.readouterr().err


def test_wrong_key_is_an_error_not_a_pass(
    server: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert server
    monkeypatch.setenv("AFR_READ_KEY", "wrong")
    assert gate("1.1.0") == 3
    assert "401" in capsys.readouterr().err


@pytest.mark.parametrize("body", ["<html>login</html>", '{"other": 1}', '{"items": [{"x": 1}]}'])
def test_an_unexpected_answer_is_an_error_not_a_verdict(
    body: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("AFR_URL", "http://recorder.test")
    monkeypatch.setenv("AFR_READ_KEY", READ_KEY)
    answer = httpx.Response(200, text=body)
    monkeypatch.setattr(httpx.Client, "get", lambda *_args, **_kwargs: answer)
    assert gate("1.1.0") == 3


def test_bad_usage_never_exits_with_a_verdict_code() -> None:
    with pytest.raises(SystemExit) as stopped:
        main(["gate"])
    assert stopped.value.code == 3


def test_bad_server_settings_are_explained_without_printing_keys(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AFR_DATABASE_URL", "postgresql://x")
    monkeypatch.setenv("AFR_INGEST_KEY", "tiny-secret")
    monkeypatch.setenv("AFR_READ_KEY", "r" * 20)
    monkeypatch.setenv("AFR_SIGNATURE_KEY", "s" * 20)
    assert main(["serve"]) == 3
    printed = capsys.readouterr().err
    assert "AFR_INGEST_KEY" in printed
    assert "tiny-secret" not in printed


def test_migrate_command(clean_database: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AFR_DATABASE_URL", clean_database)
    assert main(["migrate"]) == 0


def test_scenarios_are_varied_and_unique() -> None:
    assert len({scenario.id for scenario in SCENARIOS}) == len(SCENARIOS) == 48
    assert len({scenario.kind for scenario in SCENARIOS}) == 4


@pytest.mark.usefixtures("server")
def test_demo_suite_fails_when_the_server_refuses_the_spans(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("AFR_INGEST_KEY", "not-the-right-key")
    assert main(["demo-suite", "--agent-version", "1.0.0", "--trials", "1"]) == 3
    assert "not stored" in capsys.readouterr().err
