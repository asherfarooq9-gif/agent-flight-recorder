"""Decide whether a candidate agent version is safe to release, using paired statistics.

The question is "is the candidate proven not to be worse than the baseline by more than a margin?"
(non-inferiority), not "did we fail to notice a difference?". Too little data therefore blocks.
"""

import math
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from statistics import fmean, stdev

from scipy.stats import t as student_t


class Verdict(StrEnum):
    PASS = "pass"  # noqa: S105 - a verdict, not a password
    REGRESSION = "regression"
    INCONCLUSIVE = "inconclusive"


EXIT_CODES = {Verdict.PASS: 0, Verdict.REGRESSION: 1, Verdict.INCONCLUSIVE: 2}


@dataclass(frozen=True, slots=True)
class RunResult:
    scenario_id: str
    trial: int
    is_success: bool
    cost_usd: float | None
    duration_ms: float
    has_findings: bool


@dataclass(frozen=True, slots=True)
class Policy:
    """How much worse the candidate may be. Rates are absolute, cost and duration are relative."""

    success_margin: float = 0.10
    flagged_margin: float = 0.10
    cost_margin: float = 0.15
    duration_margin: float = 0.25
    confidence: float = 0.95  # of each bound on its own, see `interval_level`
    min_scenarios: int = 40

    def __post_init__(self) -> None:
        if not 0.5 < self.confidence < 1:
            raise ValueError("confidence must be between 0.5 and 1")
        margins = (
            self.success_margin,
            self.flagged_margin,
            self.cost_margin,
            self.duration_margin,
        )
        if min(margins) <= 0:
            raise ValueError("every margin must be above 0")
        if self.min_scenarios < 2:
            raise ValueError("min_scenarios must be at least 2")

    @property
    def interval_level(self) -> float:
        """Two bounds that each hold at 95% enclose a 90% interval."""
        return 2 * self.confidence - 1


@dataclass(frozen=True, slots=True)
class MetricResult:
    """`delta` is candidate minus baseline: a rate difference, or a relative change."""

    name: str
    baseline: float | None
    candidate: float | None
    delta: float | None
    low: float | None
    high: float | None
    limit: float
    is_relative: bool
    verdict: Verdict


@dataclass(frozen=True, slots=True)
class Report:
    verdict: Verdict
    scenarios: int
    metrics: tuple[MetricResult, ...]
    policy: Policy
    problems: tuple[str, ...] = field(default=())

    @property
    def exit_code(self) -> int:
        return EXIT_CODES[self.verdict]


@dataclass(frozen=True, slots=True)
class _Metric:
    name: str
    value: Callable[[RunResult], float | None]
    margin: float
    is_higher_better: bool = False
    is_relative: bool = False


def _metrics(policy: Policy) -> tuple[_Metric, ...]:
    return (
        _Metric("success_rate", lambda r: float(r.is_success), policy.success_margin, True),
        _Metric("flagged_rate", lambda r: float(r.has_findings), policy.flagged_margin),
        _Metric("cost_usd", lambda r: r.cost_usd, policy.cost_margin, is_relative=True),
        _Metric("duration_ms", lambda r: r.duration_ms, policy.duration_margin, is_relative=True),
    )


Grouped = dict[str, list[RunResult]]


def _by_scenario(runs: Iterable[RunResult]) -> Grouped:
    groups: Grouped = defaultdict(list)
    for run in runs:
        groups[run.scenario_id].append(run)
    return dict(groups)


def _coverage_problems(baseline: Grouped, candidate: Grouped, policy: Policy) -> list[str]:
    problems = []
    if len(baseline) < policy.min_scenarios:
        problems.append(
            f"only {len(baseline)} scenarios in the baseline, need {policy.min_scenarios}"
        )
    short = [name for name, runs in baseline.items() if len(candidate.get(name, [])) < len(runs)]
    if short:
        shown = ", ".join(sorted(short)[:5])
        problems.append(f"candidate is missing runs for {len(short)} scenarios: {shown}")
    return problems


def _scenario_means(groups: Grouped, names: Sequence[str], metric: _Metric) -> list[float] | None:
    means = []
    for name in names:
        values = [value for run in groups[name] if (value := metric.value(run)) is not None]
        if len(values) < len(groups[name]):
            return None
        mean = fmean(values)
        if metric.is_relative and mean <= 0:
            return None
        means.append(mean)
    return means


def _interval(differences: Sequence[float], confidence: float) -> tuple[float, float, float]:
    """Paired t interval. Each bound alone holds at `confidence` (one-sided)."""
    mean = fmean(differences)
    count = len(differences)
    quantile = float(student_t.ppf(confidence, count - 1))
    half_width = quantile * stdev(differences) / math.sqrt(count)
    return mean - half_width, mean, mean + half_width


def _judge(low: float, high: float, limit: float, is_higher_better: bool) -> Verdict:
    # Flip "higher is better" so that a positive number always means harm.
    harm_low, harm_high = (-high, -low) if is_higher_better else (low, high)
    if harm_high < abs(limit):
        return Verdict.PASS
    # Worse than before is not enough: the harm must surely be larger than what the policy allows.
    return Verdict.REGRESSION if harm_low > abs(limit) else Verdict.INCONCLUSIVE


def _compare(
    metric: _Metric, baseline: Grouped, candidate: Grouped, names: Sequence[str], confidence: float
) -> MetricResult:
    limit = -metric.margin if metric.is_higher_better else metric.margin
    before = _scenario_means(baseline, names, metric)
    after = _scenario_means(candidate, names, metric)
    if before is None or after is None or len(names) < 2:
        return MetricResult(
            metric.name,
            fmean(before) if before else None,
            fmean(after) if after else None,
            None,
            None,
            None,
            limit,
            metric.is_relative,
            Verdict.INCONCLUSIVE,
        )
    pairs = list(zip(before, after, strict=True))
    if metric.is_relative:
        # Log ratios treat "twice" and "half" evenly and stop one expensive scenario dominating.
        logs = _interval([math.log(new / old) for old, new in pairs], confidence)
        low, delta, high = (math.expm1(value) for value in logs)
    else:
        low, delta, high = _interval([new - old for old, new in pairs], confidence)
    verdict = _judge(low, high, limit, metric.is_higher_better)
    return MetricResult(
        metric.name,
        fmean(before),
        fmean(after),
        delta,
        low,
        high,
        limit,
        metric.is_relative,
        verdict,
    )


def evaluate(
    baseline: Iterable[RunResult], candidate: Iterable[RunResult], policy: Policy
) -> Report:
    before, after = _by_scenario(baseline), _by_scenario(candidate)
    problems = _coverage_problems(before, after, policy)
    names = sorted(before.keys() & after.keys())
    results = tuple(
        _compare(metric, before, after, names, policy.confidence) for metric in _metrics(policy)
    )
    verdicts = {result.verdict for result in results}
    if Verdict.REGRESSION in verdicts:
        verdict = Verdict.REGRESSION
    elif problems or Verdict.INCONCLUSIVE in verdicts:
        verdict = Verdict.INCONCLUSIVE
    else:
        verdict = Verdict.PASS
    return Report(verdict, len(names), results, policy, tuple(problems))
