import json
import logging
from datetime import UTC, date, datetime, timedelta

import psycopg
import pytest

from agent_flight_recorder.server.db import ensure_partitions, migrate
from agent_flight_recorder.server.logs import JsonFormatter


def test_migrations_apply_once(clean_database: str) -> None:
    assert migrate(clean_database) == []


def test_an_edited_migration_is_refused(clean_database: str) -> None:
    with psycopg.connect(clean_database) as connection:
        connection.execute("UPDATE schema_migrations SET checksum = 'other'")
    with pytest.raises(RuntimeError, match="edited after it was applied"):
        migrate(clean_database)


def test_run_lookup_only_touches_the_days_the_run_spans(clean_database: str) -> None:
    with psycopg.connect(clean_database, autocommit=True) as connection:
        ensure_partitions(connection, [date(2026, 1, day) for day in range(1, 11)])
        start = datetime(2026, 1, 5, tzinfo=UTC)
        plan = connection.execute(
            "EXPLAIN SELECT * FROM spans WHERE trace_id = 'x' AND start_time BETWEEN %s AND %s",
            [start, start + timedelta(hours=1)],
        ).fetchall()
    assert "spans_20260105" in str(plan)
    assert str(plan).count("spans_2026") - str(plan).count("spans_20260105") == 0


def test_log_lines_are_json_with_extra_fields() -> None:
    record = logging.makeLogRecord(
        {"msg": "hello %s", "args": ("x",), "dropped": 3, "levelname": "INFO"}
    )
    entry = json.loads(JsonFormatter().format(record))
    assert (entry["message"], entry["dropped"], entry["level"]) == ("hello x", 3, "info")
