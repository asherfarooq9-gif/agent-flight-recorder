"""How often does the gate make the right call? Simulates runs with a KNOWN true drop in success.

    uv run python scripts/calibrate_gate.py

"uniform": every scenario gets a little worse. "concentrated": a few scenarios break completely.
"""

import argparse
import json
import random
from collections import Counter
from pathlib import Path

from agent_flight_recorder.gate import Policy, RunResult, evaluate

SCENARIOS, TRIALS, BASE_RATE = 48, 5, 0.95


def simulate(rng: random.Random, rates: list[float]) -> list[RunResult]:
    return [
        RunResult(f"s{index}", trial, rng.random() < rate, 1.0, 1.0, False)
        for index, rate in enumerate(rates)
        for trial in range(TRIALS)
    ]


def candidate_rates(rng: random.Random, pattern: str, drop: float) -> list[float]:
    if pattern == "uniform":
        return [BASE_RATE - drop] * SCENARIOS
    broken = set(rng.sample(range(SCENARIOS), round(drop / BASE_RATE * SCENARIOS)))
    return [0.0 if index in broken else BASE_RATE for index in range(SCENARIOS)]


def measure(pattern: str, drop: float, repeats: int, seed: int) -> dict[str, object]:
    rng = random.Random(seed)
    verdicts: Counter[str] = Counter()
    true_drop = 0.0
    for _ in range(repeats):
        rates = candidate_rates(rng, pattern, drop)
        true_drop = BASE_RATE - sum(rates) / SCENARIOS
        report = evaluate(simulate(rng, [BASE_RATE] * SCENARIOS), simulate(rng, rates), Policy())
        verdicts[report.verdict.value] += 1
    shares = {name: verdicts[name] / repeats for name in ("pass", "regression", "inconclusive")}
    return {"pattern": pattern, "true_drop": abs(round(true_drop, 4)), **shares}


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=2000)
    parser.add_argument("--out", type=Path, default=Path("out/gate_calibration.json"))
    args = parser.parse_args()
    rows = [measure("uniform", 0.0, args.repeats, 1)]
    for pattern in ("uniform", "concentrated"):
        rows += [measure(pattern, drop, args.repeats, 1) for drop in (0.05, 0.10, 0.15, 0.20, 0.25)]
    setup = {"scenarios": SCENARIOS, "trials": TRIALS, "baseline_success": BASE_RATE}
    report = {"simulated": True, **setup, "margin": 0.10, "repeats": args.repeats, "rows": rows}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    for row in rows:
        print(row)


if __name__ == "__main__":
    main()
