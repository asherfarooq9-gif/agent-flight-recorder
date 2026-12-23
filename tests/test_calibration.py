"""The shipped gate must err as often as its statistics promise. Fixed seed, so never flaky."""

import pytest

from agent_flight_recorder import gate
from calibrate_gate import calibrate, find_problems


def test_gate_is_calibrated_on_every_metric() -> None:
    assert find_problems(calibrate(300)) == []


@pytest.mark.parametrize("confidence", [0.6, 0.9999])
def test_calibration_check_notices_a_wrong_interval(
    confidence: float, monkeypatch: pytest.MonkeyPatch
) -> None:
    original = gate._interval
    monkeypatch.setattr(gate, "_interval", lambda values, _: original(values, confidence))
    assert find_problems(calibrate(100)) != []
