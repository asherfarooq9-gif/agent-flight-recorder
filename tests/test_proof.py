"""The end-to-end proof must hold twice in a row, and must fail when the thing it proves is broken.

The breakage is patched in here. There is no switch in the product that turns a check off.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from agent_flight_recorder import gate
from agent_flight_recorder.demo.agent import DemoAgent
from agent_flight_recorder.gate import Verdict
from agent_flight_recorder.server import otlp
from prove import ProofFailedError, prove

pytestmark = pytest.mark.usefixtures("server")


def test_proof_holds_twice_on_the_same_database(tmp_path: Path) -> None:
    prove(tmp_path)
    prove(tmp_path)


def always(result: Any) -> Callable[..., Any]:
    return lambda *_: result


@pytest.mark.parametrize(
    ("target", "name", "broken", "claim"),
    [
        (otlp, "redact_attributes", dict, "redaction removes private values"),
        (DemoAgent, "run", always(True), "all runs of version 1.0.0 are new"),
        (gate, "_judge", always(Verdict.PASS), "the worse version is blocked"),
        (gate, "_judge", always(Verdict.REGRESSION), "the equivalent version passes"),
    ],
    ids=["no redaction", "nothing recorded", "gate passes all", "gate blocks all"],
)
def test_proof_fails_when_a_part_is_broken(
    target: object,
    name: str,
    broken: Callable[..., Any],
    claim: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(target, name, broken)
    with pytest.raises(ProofFailedError, match=claim):
        prove(tmp_path, trials=1)
