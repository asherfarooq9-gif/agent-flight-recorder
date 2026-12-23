import random
from dataclasses import replace

import pytest

from agent_flight_recorder.gate import Policy, RunResult, Verdict, evaluate


def runs(
    success: float,
    *,
    scenarios: int = 48,
    trials: int = 5,
    cost: float | None = 0.01,
    seconds: float = 2.0,
    flagged: float = 0.0,
    seed: int = 0,
) -> list[RunResult]:
    rng = random.Random(seed)
    return [
        RunResult(
            scenario_id=f"s{scenario}",
            trial=trial,
            is_success=rng.random() < success,
            cost_usd=None if cost is None else cost * rng.uniform(0.95, 1.05),
            duration_ms=seconds * 1000 * rng.uniform(0.95, 1.05),
            has_findings=rng.random() < flagged,
        )
        for scenario in range(scenarios)
        for trial in range(trials)
    ]


def metric(report, name):  # type: ignore[no-untyped-def]
    return next(m for m in report.metrics if m.name == name)


def test_equivalent_version_passes() -> None:
    report = evaluate(runs(0.95, seed=1), runs(0.95, seed=2), Policy())
    assert report.verdict is Verdict.PASS
    assert report.exit_code == 0


def test_worse_success_rate_is_a_regression() -> None:
    report = evaluate(runs(0.95, seed=1), runs(0.65, seed=2), Policy())
    assert report.verdict is Verdict.REGRESSION
    assert report.exit_code == 1
    assert metric(report, "success_rate").verdict is Verdict.REGRESSION
    assert metric(report, "success_rate").delta == pytest.approx(-0.3, abs=0.08)


@pytest.mark.parametrize(
    ("name", "worse"),
    [
        ("cost_usd", {"cost": 0.02}),
        ("duration_ms", {"seconds": 4.0}),
        ("flagged_rate", {"flagged": 0.4}),
    ],
)
def test_each_other_metric_can_block_alone(name: str, worse: dict[str, float]) -> None:
    report = evaluate(runs(0.95, seed=1), runs(0.95, seed=2, **worse), Policy())
    assert report.verdict is Verdict.REGRESSION
    blocked = [m.name for m in report.metrics if m.verdict is not Verdict.PASS]
    assert blocked == [name]


def test_better_version_passes() -> None:
    better = runs(1.0, cost=0.005, seconds=1.0, seed=2)
    assert evaluate(runs(0.7, seed=1), better, Policy()).verdict is Verdict.PASS


def test_too_few_scenarios_is_inconclusive_and_blocks() -> None:
    report = evaluate(runs(1.0, scenarios=5), runs(1.0, scenarios=5), Policy())
    assert report.verdict is Verdict.INCONCLUSIVE
    assert report.exit_code == 2
    assert "5 scenarios" in report.problems[0]


def test_missing_candidate_runs_block_so_crashes_cannot_hide() -> None:
    candidate = runs(1.0, seed=2)[:-1]
    report = evaluate(runs(1.0, seed=1), candidate, Policy())
    assert report.verdict is Verdict.INCONCLUSIVE
    assert "s47" in report.problems[0]


def test_extra_candidate_scenarios_are_ignored() -> None:
    report = evaluate(runs(0.95, seed=1), runs(0.95, scenarios=60, seed=2), Policy())
    assert report.scenarios == 48
    assert report.verdict is Verdict.PASS


def test_unpriced_runs_cannot_pass_the_cost_check() -> None:
    report = evaluate(runs(1.0, seed=1), runs(1.0, cost=None, seed=2), Policy())
    assert metric(report, "cost_usd").verdict is Verdict.INCONCLUSIVE
    assert report.verdict is Verdict.INCONCLUSIVE


def test_noisy_small_drop_is_inconclusive_not_called_a_regression() -> None:
    def failing_when(remainder: int, every: int) -> list[RunResult]:
        return [
            RunResult(r.scenario_id, r.trial, i % every != remainder, 0.01, 2000.0, False)
            for i, r in enumerate(runs(1.0, scenarios=40, trials=1))
        ]

    # 3 of 40 scenarios fail before, a different 4 of 40 after: too noisy to call either way.
    report = evaluate(failing_when(1, 13), failing_when(0, 10), Policy(success_margin=0.10))
    assert metric(report, "success_rate").verdict is Verdict.INCONCLUSIVE


def shifted(ratio: float, *, noise: float = 0.0) -> list[RunResult]:
    """Same runs as `runs(1.0)` but every cost is multiplied, by scenario-dependent noise too."""
    return [
        replace(r, cost_usd=0.01 * ratio * (1 + noise * (-1) ** int(r.scenario_id[1:])))
        for r in runs(1.0)
    ]


@pytest.mark.parametrize(
    ("ratio", "noise", "expected"),
    [
        (1.05, 0.0, Verdict.PASS),  # surely worse, surely inside the 15% margin
        (1.14, 0.2, Verdict.INCONCLUSIVE),  # surely worse, but on both sides of the margin
        (1.40, 0.2, Verdict.REGRESSION),  # surely beyond the margin
    ],
)
def test_regression_means_beyond_the_margin(ratio: float, noise: float, expected: Verdict) -> None:
    result = metric(evaluate(shifted(1.0), shifted(ratio, noise=noise), Policy()), "cost_usd")
    assert result.low > 0
    assert result.verdict is expected


def test_no_runs_at_all_is_inconclusive() -> None:
    assert evaluate([], [], Policy()).verdict is Verdict.INCONCLUSIVE


def test_policy_rejects_nonsense() -> None:
    with pytest.raises(ValueError, match="confidence"):
        Policy(confidence=1.5)
    with pytest.raises(ValueError, match="margin"):
        Policy(success_margin=0)
