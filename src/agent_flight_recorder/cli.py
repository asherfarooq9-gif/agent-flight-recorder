"""The `afr` command. Exit codes: 0 pass or done, 1 regression, 2 inconclusive, 3 error."""

import argparse
import json
import os
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import httpx

if TYPE_CHECKING:
    from agent_flight_recorder.gate import MetricResult, Policy, Report, RunResult

EXIT_ERROR = 3
ATTEMPTS = 3
RETRY_DELAY_S = 1.0
TIMEOUT_S = 15


class CommandError(Exception):
    """A problem to show to the user without a traceback."""


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        # argparse would exit with 2, which here means "inconclusive".
        self.print_usage(sys.stderr)
        self.exit(EXIT_ERROR, f"error: {message}\n")


def _environment(name: str) -> str:
    if not (value := os.environ.get(name)):
        raise CommandError(f"set the environment variable {name}")
    return value


def _get(client: httpx.Client, path: str, params: dict[str, str]) -> Any:
    """GET with a few retries; anything else than a good answer is an error, never a pass."""
    problem = ""
    for attempt in range(ATTEMPTS):
        if attempt:
            time.sleep(RETRY_DELAY_S * attempt)
        try:
            response = client.get(path, params=params)
        except httpx.TransportError as error:
            problem = f"cannot reach {client.base_url}: {error}"
            continue
        if response.status_code < 400:
            try:
                return response.json()
            except ValueError as error:
                raise CommandError(f"{client.base_url} did not answer with JSON") from error
        problem = f"{client.base_url} answered {response.status_code}: {response.text[:200]}"
        if response.status_code < 500:
            break
    raise CommandError(problem)


def _fetch_results(client: httpx.Client, agent: str, version: str) -> "list[RunResult]":
    from agent_flight_recorder.gate import RunResult

    answer = _get(client, "/api/results", {"agent": agent, "version": version})
    try:
        return [RunResult(**item) for item in answer["items"]]
    except (KeyError, TypeError) as error:
        raise CommandError(f"{client.base_url} is not a flight recorder of this version") from error


def _percent(value: float | None) -> str:
    return "n/a" if value is None else f"{value:+.1%}"


def _metric_line(metric: "MetricResult") -> str:
    def plain(value: float | None) -> str:
        return "n/a" if value is None else f"{value:.4g}"

    interval = f"{_percent(metric.low)} to {_percent(metric.high)}"
    return (
        f"{metric.name:<13} {plain(metric.baseline):>9} {plain(metric.candidate):>9} "
        f"{_percent(metric.delta):>8}  {interval:<19} {_percent(metric.limit):>7}  {metric.verdict}"
    )


def _render(report: "Report", args: argparse.Namespace) -> str:
    interval = f"{report.policy.interval_level:.0%} interval"
    header = (
        f"{'metric':<13} {'baseline':>9} {'candidate':>9} {'change':>8}  "
        f"{interval:<19} {'limit':>7}  verdict"
    )
    return "\n".join(
        [
            f"{args.agent}: {args.baseline} -> {args.candidate}, {report.scenarios} scenarios",
            header,
            *(_metric_line(metric) for metric in report.metrics),
            *(f"problem: {problem}" for problem in report.problems),
            f"RESULT: {report.verdict.upper()}",
        ]
    )


def _policy(args: argparse.Namespace) -> "Policy":
    from agent_flight_recorder.gate import Policy

    try:
        return Policy(
            success_margin=args.success_margin,
            flagged_margin=args.flagged_margin,
            cost_margin=args.cost_margin,
            duration_margin=args.duration_margin,
            min_scenarios=args.min_scenarios,
        )
    except ValueError as error:
        raise CommandError(str(error)) from error


def _gate(args: argparse.Namespace) -> int:
    from agent_flight_recorder.gate import evaluate

    headers = {"authorization": f"Bearer {_environment('AFR_READ_KEY')}"}
    policy = _policy(args)
    if args.baseline == args.candidate:
        raise CommandError("baseline and candidate are the same version")
    with httpx.Client(
        base_url=_environment("AFR_URL"), headers=headers, timeout=TIMEOUT_S
    ) as client:
        baseline = _fetch_results(client, args.agent, args.baseline)
        candidate = _fetch_results(client, args.agent, args.candidate)
    report = evaluate(baseline, candidate, policy)
    print(_render(report, args))
    if args.json:
        names = {"agent": args.agent, "baseline": args.baseline, "candidate": args.candidate}
        text = json.dumps({**names, **asdict(report)}, indent=2)
        args.json.write_text(text + "\n", encoding="utf-8")
    return report.exit_code


def _demo_suite(args: argparse.Namespace) -> int:
    from agent_flight_recorder.demo.agent import SCENARIOS, DemoAgent

    try:
        agent = DemoAgent(args.agent_version)
    except ValueError as error:
        raise CommandError(str(error)) from error
    try:
        results = [
            agent.run(scenario, trial) for scenario in SCENARIOS for trial in range(args.trials)
        ]
    finally:
        agent.close()
    if agent.lost_spans:
        raise CommandError(
            f"{agent.lost_spans} spans were not stored; check AFR_URL and AFR_INGEST_KEY"
        )
    print(f"version {args.agent_version}: {sum(results)}/{len(results)} runs correct (synthetic)")
    return 0


def _migrate(_: argparse.Namespace) -> int:
    from agent_flight_recorder.server.db import migrate

    applied = migrate(_environment("AFR_DATABASE_URL"))
    print(f"applied: {', '.join(applied) or 'nothing new'}")
    return 0


def _serve(args: argparse.Namespace) -> int:
    import uvicorn
    from pydantic import ValidationError

    from agent_flight_recorder.server.app import create_app
    from agent_flight_recorder.server.config import Settings
    from agent_flight_recorder.server.logs import configure_logging

    try:
        settings = Settings()  # filled from the environment
    except ValidationError as error:
        # Do not print the error itself: it contains the rejected key.
        details = [
            f"AFR_{'_'.join(map(str, item['loc'])).upper() or 'KEYS'}: {item['msg']}"
            for item in error.errors()
        ]
        raise CommandError("; ".join(details)) from None
    configure_logging()
    uvicorn.run(
        create_app(settings),
        host=args.host,
        port=args.port,
        log_config=None,
        access_log=False,
        timeout_graceful_shutdown=10,
    )
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="afr", description=__doc__)
    commands = parser.add_subparsers(required=True)

    serve = commands.add_parser("serve", help="run the server")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.set_defaults(run=_serve)

    commands.add_parser("migrate", help="update the database schema").set_defaults(run=_migrate)

    demo = commands.add_parser("demo-suite", help="run the offline demo agent over its scenarios")
    demo.add_argument("--agent-version", required=True)
    demo.add_argument("--trials", type=int, default=5)
    demo.set_defaults(run=_demo_suite)

    gate = commands.add_parser("gate", help="compare two versions; non-zero exit blocks a release")
    gate.add_argument("--agent", required=True)
    gate.add_argument("--baseline", required=True)
    gate.add_argument("--candidate", required=True)
    gate.add_argument("--success-margin", type=float, default=0.10)
    gate.add_argument("--flagged-margin", type=float, default=0.10)
    gate.add_argument("--cost-margin", type=float, default=0.15)
    gate.add_argument("--duration-margin", type=float, default=0.25)
    gate.add_argument("--min-scenarios", type=int, default=40)
    gate.add_argument("--json", type=Path, help="also write the full report to this file")
    gate.set_defaults(run=_gate)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        code: int = args.run(args)
    except CommandError as error:
        print(f"error: {error}", file=sys.stderr)
        return EXIT_ERROR
    return code


if __name__ == "__main__":
    sys.exit(main())
