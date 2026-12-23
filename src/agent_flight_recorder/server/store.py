"""Write spans and keep each run's summary row correct. Safe to repeat and safe in parallel."""

import json
from collections.abc import Sequence
from dataclasses import asdict, fields
from datetime import date, datetime
from decimal import Decimal
from itertools import groupby
from typing import Any

from psycopg.rows import TupleRow
from psycopg_pool import ConnectionPool

from agent_flight_recorder.server.db import Connection, ensure_partitions
from agent_flight_recorder.server.detectors import Budget
from agent_flight_recorder.server.otlp import SpanRecord
from agent_flight_recorder.server.summary import SpanFacts, summarise

Pool = ConnectionPool[Any]

_SPAN_COLUMNS = ", ".join(field.name for field in fields(SpanRecord))
_FACT_COLUMNS = ", ".join(SpanFacts._fields)

# Column names below come from our own classes, never from a request, so building SQL is safe here.
_LOCK_RUNS = """
INSERT INTO runs AS r (trace_id, first_span_at, last_span_at)
SELECT trace_id, first_span_at, last_span_at
FROM jsonb_to_recordset(%s::jsonb)
    AS b(trace_id text, first_span_at timestamptz, last_span_at timestamptz)
ORDER BY trace_id
ON CONFLICT (trace_id) DO UPDATE
SET first_span_at = LEAST(r.first_span_at, EXCLUDED.first_span_at),
    last_span_at = GREATEST(r.last_span_at, EXCLUDED.last_span_at)
RETURNING first_span_at, last_span_at
"""
_INSERT_SPANS = f"""
INSERT INTO spans ({_SPAN_COLUMNS})
SELECT {_SPAN_COLUMNS} FROM jsonb_populate_recordset(NULL::spans, %s::jsonb)
ON CONFLICT DO NOTHING
"""  # noqa: S608
_READ_FACTS = f"""
SELECT {_FACT_COLUMNS} FROM spans
WHERE trace_id = ANY(%s) AND start_time BETWEEN %s AND %s
ORDER BY trace_id, start_time, span_id
"""  # noqa: S608
_SUMMARY_COLUMNS = (
    "service_name",
    "agent_name",
    "agent_version",
    "scenario_id",
    "trial",
    "score",
    "status",
    "duration_ms",
    "span_count",
    "model_calls",
    "tool_calls",
    "error_count",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "unpriced_calls",
    "finding_count",
    "findings",
)
_UPDATE_RUNS = f"""
UPDATE runs SET {", ".join(f"{name} = s.{name}" for name in _SUMMARY_COLUMNS)}
FROM jsonb_populate_recordset(NULL::runs, %s::jsonb) AS s
WHERE runs.trace_id = s.trace_id
"""  # noqa: S608


def _to_json(value: Any) -> str:
    def encode(item: Any) -> str:
        if isinstance(item, datetime):
            return item.isoformat()
        if isinstance(item, Decimal):
            return str(item)
        raise TypeError(f"cannot store {type(item).__name__}")

    return json.dumps(value, default=encode)


class SpanStore:
    def __init__(self, pool: Pool, budget: Budget) -> None:
        self._pool = pool
        self._budget = budget
        self._known_days: frozenset[date] = frozenset()

    def save(self, records: Sequence[SpanRecord]) -> int:
        """Store a batch in one transaction and return how many spans were new."""
        if not records:
            return 0
        with self._pool.connection() as connection:
            self._prepare_days(connection, {record.start_time.date() for record in records})
            with connection.transaction():
                return self._save(connection, records)

    def _prepare_days(self, connection: Connection, days: set[date]) -> None:
        if missing := days - self._known_days:
            ensure_partitions(connection, missing)
            self._known_days |= missing

    def _save(self, connection: Connection, records: Sequence[SpanRecord]) -> int:
        traces = _trace_bounds(records)
        # Taking the run rows first, in a fixed order, makes parallel batches of one run wait for
        # each other. Without it, both could count only their own spans.
        bounds = connection.execute(_LOCK_RUNS, [_to_json(traces)]).fetchall()
        stored = connection.execute(
            _INSERT_SPANS, [_to_json([asdict(record) for record in records])]
        ).rowcount
        # The time range lets PostgreSQL skip every partition the runs do not touch.
        earliest, latest = min(row[0] for row in bounds), max(row[1] for row in bounds)
        rows = connection.execute(
            _READ_FACTS, [[trace["trace_id"] for trace in traces], earliest, latest]
        ).fetchall()
        connection.execute(_UPDATE_RUNS, [_to_json(self._summaries(rows))])
        return stored

    def _summaries(self, rows: Sequence[TupleRow]) -> list[dict[str, Any]]:
        facts = (SpanFacts._make(row) for row in rows)
        return [
            summarise(list(spans), self._budget)
            for _, spans in groupby(facts, key=lambda span: span.trace_id)
        ]


def _trace_bounds(records: Sequence[SpanRecord]) -> list[dict[str, Any]]:
    starts: dict[str, list[datetime]] = {}
    for record in records:
        starts.setdefault(record.trace_id, []).append(record.start_time)
    return [
        {"trace_id": trace_id, "first_span_at": min(times), "last_span_at": max(times)}
        for trace_id, times in starts.items()
    ]
