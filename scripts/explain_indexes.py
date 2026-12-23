"""Show what each index buys, on synthetic rows, using the application's own queries.

    uv run python scripts/explain_indexes.py

Needs AFR_DATABASE_URL. Works in its own schema, `afr_explain`, and removes it afterwards.
"""

import argparse
import os
import re
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg
from psycopg import ClientCursor
from psycopg.conninfo import make_conninfo

from agent_flight_recorder.server import queries, store
from agent_flight_recorder.server.db import ensure_partitions, migrate

SCHEMA = "afr_explain"
DAYS, RUNS, SPANS_PER_RUN = 30, 60_000, 8

SEED_RUNS = """
INSERT INTO runs (trace_id, first_span_at, last_span_at, agent_name, agent_version, scenario_id,
                  trial, status, score, finding_count)
SELECT md5(n::text), t, t + interval '8 seconds', 'agent-' || n %% 5, 'v' || n %% 40,
       's' || n %% 48, n %% 5, 'ok', 1, (n %% 100 = 0)::int
FROM (SELECT n, %(start)s::timestamptz + n * %(days)s * interval '1 day' / %(runs)s AS t
      FROM generate_series(0, %(runs)s - 1) AS n) AS seed
"""
SEED_SPANS = """
INSERT INTO spans (trace_id, span_id, name, start_time, end_time, is_error, attributes, events)
SELECT trace_id, lpad(to_hex(k), 16, '0'), 'chat', first_span_at + k * interval '1 second',
       first_span_at + (k + 1) * interval '1 second', false, '{"k": "v"}', '[]'
FROM runs, generate_series(0, %s - 1) AS k
"""


def explain(cursor: ClientCursor[Any], query: str, params: Any) -> tuple[str, float]:
    cursor.execute("EXPLAIN (ANALYZE, BUFFERS, COSTS OFF, TIMING OFF) " + query, params)
    plan = "\n".join(row[0] for row in cursor.fetchall())
    found = re.search(r"Execution Time: ([\d.]+) ms", plan)
    return plan, float(found[1]) if found else 0.0


def shorten(plan: str) -> str:
    """Keep the tree and drop long column lists and planning details."""
    lines = [line[:140] for line in plan.splitlines()]
    kept = [line for line in lines if not re.search(r"Planning:|Memory Usage: 2|Sort Key", line)]
    return "\n".join(kept[:14] + (["  ..."] if len(kept) > 14 else []))


def cases(trace_id: str, start: datetime) -> list[tuple[str, str, Any, str]]:
    everything = {
        "agent": None, "version": None, "status": None, "flagged": False,
        "before_time": start + timedelta(days=DAYS / 2), "before_id": "f" * 32, "limit": 51,
    }  # fmt: skip
    results = {"agent": "agent-1", "version": "v1", "success": 0.5}
    facts = [[trace_id], start, start + timedelta(days=DAYS)]
    return [
        ("Run list, a page in the middle", queries._LIST_RUNS, everything, "runs_recent"),
        ("Only flagged runs", queries._LIST_RUNS, {**everything, "flagged": True}, "runs_flagged"),
        ("Gate results of one version", queries._RESULTS, results, "runs_version_results"),
        ("All spans of one run (all days)", store._READ_FACTS, facts, "spans_pkey"),
    ]


def compare_indexes(connection: psycopg.Connection[Any], start: datetime) -> list[str]:
    [trace_id] = connection.execute("SELECT trace_id FROM runs OFFSET 31000 LIMIT 1").fetchone()
    cursor = ClientCursor(connection)
    summary, plans = [], []
    for title, query, params, index in cases(trace_id, start):
        explain(cursor, query, params)  # warm the cache so both plans are compared fairly
        with_plan, with_ms = explain(cursor, query, params)
        with connection.transaction(force_rollback=True):
            drop = (
                "ALTER TABLE spans DROP CONSTRAINT spans_pkey"
                if index == "spans_pkey"
                else f"DROP INDEX {index}"
            )
            connection.execute(drop)
            without_plan, without_ms = explain(cursor, query, params)
        summary.append(f"| {title} | `{index}` | {with_ms:.2f} | {without_ms:.2f} |")
        plans += [f"### {title}", "", f"With `{index}`:", "```", shorten(with_plan), "```"]
        plans += ["Without it:", "```", shorten(without_plan), "```", ""]
    header = ["| Query | Index | With (ms) | Without (ms) |", "|---|---|---:|---:|"]
    return [*header, *summary, "", *plans]


def compare_retention(connection: psycopg.Connection[Any], start: datetime) -> list[str]:
    day = start + timedelta(days=3)
    timings = []
    for statement in (
        f"DELETE FROM spans WHERE start_time >= '{day}' AND start_time < '{day}'::timestamptz + '1 day'",  # noqa: E501
        f"DROP TABLE spans_{day:%Y%m%d}",
    ):
        with connection.transaction(force_rollback=True):
            began = time.perf_counter()
            connection.execute(statement)
            timings.append((time.perf_counter() - began) * 1000)
    return [
        "### Removing one day of spans",
        "",
        f"`DELETE`: {timings[0]:.1f} ms. `DROP TABLE` of the partition: {timings[1]:.1f} ms.",
        "`DELETE` also leaves dead rows for vacuum to clean; dropping a partition does not.",
        "",
    ]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, default=Path("out/explain.md"))
    args = parser.parse_args()
    url = make_conninfo(os.environ["AFR_DATABASE_URL"], options=f"-c search_path={SCHEMA}")
    start = datetime(2026, 1, 1, tzinfo=UTC)
    with psycopg.connect(url, autocommit=True) as connection:
        connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
        connection.execute(f"CREATE SCHEMA {SCHEMA}")
        try:
            migrate(url)
            ensure_partitions(connection, [(start + timedelta(days=d)).date() for d in range(31)])
            connection.execute(SEED_RUNS, {"start": start, "days": DAYS, "runs": RUNS})
            connection.execute(SEED_SPANS, [SPANS_PER_RUN])
            connection.execute("VACUUM ANALYZE runs")
            connection.execute("VACUUM ANALYZE spans")
            [version] = connection.execute("SHOW server_version").fetchone()
            body = [*compare_indexes(connection, start), *compare_retention(connection, start)]
        finally:
            connection.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    intro = [
        "# What each index buys",
        "",
        f"PostgreSQL {version.split()[0]}, {RUNS:,} synthetic runs, {RUNS * SPANS_PER_RUN:,} "
        f"synthetic spans over {DAYS} daily partitions, warm cache.",
        "Made by `uv run python scripts/explain_indexes.py`.",
        "",
    ]
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join([*intro, *body]), encoding="utf-8", newline="\n")
    print("\n".join(body[:6]))


if __name__ == "__main__":
    main()
