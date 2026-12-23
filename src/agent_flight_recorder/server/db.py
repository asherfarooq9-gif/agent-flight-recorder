"""Schema migrations, daily partitions and retention."""

import hashlib
from collections.abc import Iterable
from datetime import UTC, date, datetime, time, timedelta
from importlib import resources
from typing import Any

import psycopg
from psycopg import sql

# Any fixed numbers work; they only have to be the same in every process.
_MIGRATION_LOCK = 7_301_001
_PARTITION_LOCK = 7_301_002
_PREFIX = "spans_"

Connection = psycopg.Connection[Any]


def migrate(database_url: str) -> list[str]:
    """Apply new migration files in order, all or nothing. Safe to run from several processes."""
    folder = resources.files("agent_flight_recorder.server") / "migrations"
    files = sorted((f for f in folder.iterdir() if f.name.endswith(".sql")), key=lambda f: f.name)
    applied = []
    with psycopg.connect(database_url, connect_timeout=10) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(%s)", [_MIGRATION_LOCK])
        connection.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "name text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz DEFAULT now())"
        )
        done: dict[str, str] = dict(
            connection.execute("SELECT name, checksum FROM schema_migrations").fetchall()
        )
        for file in files:
            script = file.read_bytes().replace(b"\r\n", b"\n")
            checksum = hashlib.sha256(script).hexdigest()
            if file.name in done:
                if done[file.name] != checksum:
                    raise RuntimeError(f"{file.name} was edited after it was applied")
                continue
            connection.execute(script)
            connection.execute(
                "INSERT INTO schema_migrations (name, checksum) VALUES (%s, %s)",
                [file.name, checksum],
            )
            applied.append(file.name)
    return applied


def ensure_partitions(connection: Connection, days: Iterable[date]) -> None:
    with connection.transaction():
        connection.execute("SELECT pg_advisory_xact_lock(%s)", [_PARTITION_LOCK])
        for day in sorted(days):
            start = datetime(day.year, day.month, day.day, tzinfo=UTC)
            connection.execute(
                sql.SQL(
                    "CREATE TABLE IF NOT EXISTS {} PARTITION OF spans FOR VALUES FROM ({}) TO ({})"
                ).format(
                    sql.Identifier(f"{_PREFIX}{day:%Y%m%d}"),
                    sql.Literal(start.isoformat()),
                    sql.Literal((start + timedelta(days=1)).isoformat()),
                )
            )


def maintain(connection: Connection, now: datetime, retention: timedelta) -> list[str]:
    """Create the next days' partitions, then drop days that are fully past retention."""
    ensure_partitions(connection, [now.date() + timedelta(days=offset) for offset in range(3)])
    # Whole days: a run and its spans must leave together, and spans leave one day at a time.
    cutoff = datetime.combine((now - retention).date(), time.min, UTC)
    rows = connection.execute(
        "SELECT inhrelid::regclass::text FROM pg_inherits WHERE inhparent = 'spans'::regclass"
    ).fetchall()
    # Names sort like dates.
    expired = [name for (name,) in rows if name < f"{_PREFIX}{cutoff:%Y%m%d}"]
    for name in expired:
        connection.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(name)))
    connection.execute("DELETE FROM runs WHERE last_span_at < %s", [cutoff])
    return expired
