"""How often does the gate, as shipped, make the right call? Simulates KNOWN true changes.

    uv run python scripts/calibrate_gate.py

One measure changes at a time, by a multiple of its own margin from the default `Policy`; the other
three keep their true value but still vary by chance. "uniform": every scenario changes a little.
"concentrated": a few scenarios fail completely. Exits with 1 when the error rates are off.
"""

import argparse
import json
import random
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from agent_flight_recorder.gate import Policy, RunResult, Verdict, evaluate

SCENARIOS, TRIALS, SUCCESS, FLAGGED = 48, 5, 0.95, 0.03
NOISE = {"cost_usd": 0.35, "duration_ms": 0.35}  # spread of the logarithm between trials
POLICY = Policy()
MARGINS = {
    "success_rate": POLICY.success_margin,
    "flagged_rate": POLICY.flagged_margin,
    "cost_usd": POLICY.cost_margin,
    "duration_ms": POLICY.duration_margin,
}
STEPS = (0.5, 1.0, 1.5, 2.0)
Row = dict[str, Any]


def simulate(rng: random.Random, changes: dict[str, float], broken: set[int]) -> list[RunResult]:
    def noisy(metric: str, index: int) -> float:
        level = (1 + index % 5) * (1 + changes.get(metric, 0.0))
        return level * rng.lognormvariate(0, NOISE[metric])

    success = SUCCESS - changes.get("success_rate", 0.0)
    flagged = FLAGGED + changes.get("flagged_rate", 0.0)
    return [
        RunResult(
            f"s{index}",
            trial,
            index not in broken and rng.random() < success,
            noisy("cost_usd", index),
            noisy("duration_ms", index),
            rng.random() < flagged,
        )
        for index in range(SCENARIOS)
        for trial in range(TRIALS)
    ]


def measure(metric: str | None, step: float, repeats: int, pattern: str = "uniform") -> Row:
    rng = random.Random(f"{metric}/{step}/{pattern}")
    change = MARGINS[metric] * step if metric else 0.0
    is_uniform = pattern == "uniform"
    changes = {metric: change} if metric and is_uniform else {}
    count = 0 if is_uniform else round(change / SUCCESS * SCENARIOS)
    own: Counter[str] = Counter()
    whole: Counter[str] = Counter()
    for _ in range(repeats):
        broken = set(rng.sample(range(SCENARIOS), count))
        report = evaluate(simulate(rng, {}, set()), simulate(rng, changes, broken), POLICY)
        whole[report.verdict.value] += 1
        own.update(m.verdict.value for m in report.metrics if m.name == metric)

    def shares(counts: Counter[str]) -> dict[str, float]:
        return {verdict.value: counts[verdict.value] / repeats for verdict in Verdict}

    true_change = change if is_uniform else count / SCENARIOS * SUCCESS
    row: Row = {"changed": metric, "pattern": pattern, "times_margin": step}
    row |= {"true_harm": round(true_change, 4), "gate": shares(whole)}
    return row | ({"metric_alone": shares(own)} if metric else {})


def calibrate(repeats: int) -> list[Row]:
    rows = [measure(None, 0.0, repeats)]
    rows += [measure(metric, step, repeats) for metric in MARGINS for step in STEPS]
    return rows + [measure("success_rate", step, repeats, "concentrated") for step in STEPS]


def find_problems(rows: list[Row]) -> list[str]:
    """Each bound is built to be wrong 5% of the time. Leaves room for chance in 300 repeats."""
    problems = []
    if (blocked := 1 - rows[0]["gate"]["pass"]) > 0.05:
        problems.append(f"an equivalent version is not passed in {blocked:.1%} of cases")
    for row in rows[1:]:
        name = f"{row['changed']} ({row['pattern']}) at {row['times_margin']} x margin"
        alone, step = row["metric_alone"], row["times_margin"]
        if step == 1.0 and row["pattern"] == "uniform":
            if not 0.01 <= alone["pass"] <= 0.10:
                problems.append(f"{name}: passed {alone['pass']:.1%}, designed for 5%")
            if not 0.01 <= alone["regression"] <= 0.10:
                problems.append(f"{name}: called regression {alone['regression']:.1%}, not 5%")
        if step == 2.0 and row["gate"]["pass"] > 0.01:
            problems.append(f"{name}: a clearly worse version passed {row['gate']['pass']:.1%}")
    return problems


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=2000)
    parser.add_argument("--out", type=Path, default=Path("out/gate_calibration.json"))
    args = parser.parse_args()
    rows = calibrate(args.repeats)
    problems = find_problems(rows)
    setup = {"scenarios": SCENARIOS, "trials": TRIALS, "success": SUCCESS, "flagged": FLAGGED}
    report = {"simulated": True, "repeats": args.repeats, **setup, "log_noise": NOISE}
    report |= {"margins": MARGINS, "problems": problems, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        print(row)
    sys.exit("\n".join(problems) or None)


if __name__ == "__main__":
    main()
