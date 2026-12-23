"""Prove the headline claims against a running server, with runs recorded just now.

    uv run python scripts/prove.py

Needs AFR_URL, AFR_INGEST_KEY and AFR_READ_KEY. Can be repeated on the same database. Exits with 1
and names the broken claim when one does not hold; tests/test_proof.py breaks each one to show that.
"""

import os
import secrets
import sys
from pathlib import Path

import httpx

from agent_flight_recorder import Recorder
from agent_flight_recorder.cli import main as afr
from agent_flight_recorder.demo.agent import AGENT_NAME, SCENARIOS

BASELINE, EQUIVALENT, WORSE = "1.0.0", "1.1.0", "2.0.0"
# Fake, and assembled here so that secret scanners stay quiet.
PRIVATE_VALUES = (
    "canary.person@example.com",
    "4111 1111 1111 1111",
    "sk-" + "canary" * 5,
    "canary-word",
)


class ProofFailedError(Exception):
    """A claim of the README does not hold."""


def check(is_true: bool, claim: str) -> None:
    if not is_true:
        raise ProofFailedError(claim)
    print(f"holds: {claim}", flush=True)


def check_redaction(api: httpx.Client) -> None:
    agent, marker = f"proof-{secrets.token_hex(6)}", secrets.token_hex(8)
    recorder = Recorder(agent_name=agent, agent_version="1")

    @recorder.tool
    def send_receipt(note: str) -> str:
        return note

    with recorder.run():
        *values, password = PRIVATE_VALUES
        send_receipt(f"{marker} {' '.join(values)} {{'password': '{password}'}}")
    recorder.close()

    [run] = api.get("/api/runs", params={"agent": agent}).raise_for_status().json()["items"]
    stored = api.get(f"/api/runs/{run['trace_id']}").raise_for_status().text
    # Without the marker, a recorder that stores nothing would pass as well.
    check(marker in stored, "harmless text of a tool call is stored")
    check(not any(value in stored for value in PRIVATE_VALUES), "redaction removes private values")


def count_runs(api: httpx.Client, version: str) -> int:
    items = api.get("/api/versions").raise_for_status().json()["items"]
    key = (AGENT_NAME, version)
    return sum(i["scored_runs"] for i in items if (i["agent_name"], i["agent_version"]) == key)


def check_gate(api: httpx.Client, trials: int, out: Path) -> None:
    for version in (BASELINE, EQUIVALENT, WORSE):
        before = count_runs(api, version)
        code = afr(["demo-suite", "--agent-version", version, "--trials", str(trials)])
        added = count_runs(api, version) - before
        # Old runs in the database must not be able to carry the proof.
        is_new = code == 0 and added == trials * len(SCENARIOS)
        check(is_new, f"all runs of version {version} are new")
    for version, name, expected, claim in (
        (EQUIVALENT, "equivalent", 0, "the equivalent version passes"),
        (WORSE, "worse", 1, "the worse version is blocked with exit code 1"),
    ):
        versions = ["--baseline", BASELINE, "--candidate", version]
        report = ["--json", str(out / f"gate_{name}.json")]
        check(afr(["gate", "--agent", AGENT_NAME, *versions, *report]) == expected, claim)


def prove(out: Path, trials: int = 5) -> None:
    out.mkdir(parents=True, exist_ok=True)
    headers = {"authorization": f"Bearer {os.environ['AFR_READ_KEY']}"}
    with httpx.Client(base_url=os.environ["AFR_URL"], headers=headers, timeout=30) as api:
        check_redaction(api)
        check_gate(api, trials, out)


if __name__ == "__main__":
    try:
        prove(Path("out"))
    except ProofFailedError as error:
        sys.exit(f"DOES NOT HOLD: {error}")
