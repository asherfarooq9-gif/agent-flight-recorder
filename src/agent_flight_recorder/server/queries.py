"""Read side: run list, one run, versions and gate results."""

import base64
import binascii
from datetime import datetime
from typing import Any, Literal

from psycopg.rows import class_row, scalar_row
from pydantic import BaseModel

from agent_flight_recorder.gate import RunResult
from agent_flight_recorder.server.store import Pool

MAX_SPANS = 2000
SUCCESS_SCORE = 0.5

RunStatus = Literal["incomplete", "ok", "error"]


class RunSummary(BaseModel):
    trace_id: str
    started_at: datetime
    service_name: str | None
    agent_name: str | None
    agent_version: str | None
    scenario_id: str | None
    trial: int | None
    status: RunStatus
    score: float | None
    duration_ms: float
    span_count: int
    model_calls: int
    tool_calls: int
    error_count: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    unpriced_calls: int
    finding_count: int


class RunPage(BaseModel):
    items: list[RunSummary]
    next_cursor: str | None


class FindingView(BaseModel):
    detector: str
    message: str
    span_ids: list[str]


class SpanView(BaseModel):
    span_id: str
    parent_span_id: str | None
    name: str
    operation: str | None
    offset_ms: float
    duration_ms: float
    is_error: bool
    status_message: str | None
    error_type: str | None
    model: str | None
    input_tokens: int | None
    output_tokens: int | None
    cached_tokens: int | None
    cost_usd: float | None
    price_version: str | None
    tool_name: str | None
    attributes: dict[str, Any]
    events: list[dict[str, Any]]


class RunDetail(BaseModel):
    run: RunSummary
    findings: list[FindingView]
    spans: list[SpanView]
    is_truncated: bool


class VersionView(BaseModel):
    agent_name: str
    agent_version: str
    runs: int
    scored_runs: int
    last_run_at: datetime


class InvalidCursor(ValueError):
    """The cursor was not produced by this API."""


_RUN_COLUMNS = ", ".join(
    "first_span_at AS started_at" if name == "started_at" else name
    for name in RunSummary.model_fields
)
_LIST_RUNS = f"""
SELECT {_RUN_COLUMNS} FROM runs
WHERE (%(agent)s::text IS NULL OR agent_name = %(agent)s)
  AND (%(version)s::text IS NULL OR agent_version = %(version)s)
  AND (%(status)s::text IS NULL OR status = %(status)s)
  AND (NOT %(flagged)s OR finding_count > 0)
  AND (%(before_time)s::timestamptz IS NULL
       OR (first_span_at, trace_id) < (%(before_time)s, %(before_id)s))
ORDER BY first_span_at DESC, trace_id DESC
LIMIT %(limit)s
"""  # noqa: S608
_RUN = f"SELECT {_RUN_COLUMNS} FROM runs WHERE trace_id = %s"  # noqa: S608
_SPANS = """
SELECT s.*,
       extract(epoch FROM s.start_time - r.first_span_at)::float8 * 1000 AS offset_ms,
       extract(epoch FROM s.end_time - s.start_time)::float8 * 1000 AS duration_ms
FROM runs r JOIN spans s
  ON s.trace_id = r.trace_id AND s.start_time BETWEEN r.first_span_at AND r.last_span_at
WHERE r.trace_id = %s
ORDER BY s.start_time, s.span_id
LIMIT %s
"""
_VERSIONS = """
SELECT agent_name, agent_version, count(*) AS runs, count(scenario_id) AS scored_runs,
       max(first_span_at) AS last_run_at
FROM runs WHERE agent_name IS NOT NULL AND agent_version IS NOT NULL
GROUP BY agent_name, agent_version
ORDER BY last_run_at DESC, agent_name, agent_version DESC
LIMIT 200
"""
# A run that never finished has no root span and so no scenario; the gate then sees it as missing.
_RESULTS = """
SELECT DISTINCT ON (scenario_id, trial) scenario_id, trial,
       status = 'ok' AND coalesce(score, 0) >= %(success)s AS is_success,
       cost_usd::float8 AS cost_usd, duration_ms, finding_count > 0 AS has_findings
FROM runs
WHERE agent_name = %(agent)s AND agent_version = %(version)s
  AND scenario_id IS NOT NULL AND trial IS NOT NULL
ORDER BY scenario_id, trial, first_span_at DESC
"""


def _encode_cursor(run: RunSummary) -> str:
    return base64.urlsafe_b64encode(
        f"{run.started_at.isoformat()}|{run.trace_id}".encode()
    ).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, str]:
    try:
        time, trace_id = base64.urlsafe_b64decode(cursor.encode()).decode().split("|")
        return datetime.fromisoformat(time), trace_id
    except (ValueError, binascii.Error) as error:
        raise InvalidCursor("cursor is not valid") from error


class RunReader:
    def __init__(self, pool: Pool) -> None:
        self._pool = pool

    def list_runs(
        self,
        *,
        limit: int,
        cursor: str | None,
        agent: str | None,
        version: str | None,
        status: RunStatus | None,
        is_flagged: bool,
    ) -> RunPage:
        before_time, before_id = _decode_cursor(cursor) if cursor else (None, None)
        params = {
            "agent": agent,
            "version": version,
            "status": status,
            "flagged": is_flagged,
            "before_time": before_time,
            "before_id": before_id,
            "limit": limit + 1,  # one extra row tells us whether another page exists
        }
        with self._pool.connection() as connection:
            rows = connection.cursor(row_factory=class_row(RunSummary)).execute(_LIST_RUNS, params)
            runs = rows.fetchall()
        items = runs[:limit]
        return RunPage(
            items=items, next_cursor=_encode_cursor(items[-1]) if len(runs) > limit else None
        )

    def get_run(self, trace_id: str) -> RunDetail | None:
        with self._pool.connection() as connection, connection.transaction():
            run = (
                connection.cursor(row_factory=class_row(RunSummary))
                .execute(_RUN, [trace_id])
                .fetchone()
            )
            if run is None:
                return None
            findings = (
                connection.cursor(row_factory=scalar_row)
                .execute("SELECT findings FROM runs WHERE trace_id = %s", [trace_id])
                .fetchone()
            )
            spans = (
                connection.cursor(row_factory=class_row(SpanView))
                .execute(_SPANS, [trace_id, MAX_SPANS + 1])
                .fetchall()
            )
        return RunDetail(
            run=run,
            findings=findings or [],
            spans=spans[:MAX_SPANS],
            is_truncated=len(spans) > MAX_SPANS,
        )

    def list_versions(self) -> list[VersionView]:
        with self._pool.connection() as connection:
            cursor = connection.cursor(row_factory=class_row(VersionView))
            versions: list[VersionView] = cursor.execute(_VERSIONS).fetchall()
        return versions

    def results(self, agent: str, version: str) -> list[RunResult]:
        params = {"agent": agent, "version": version, "success": SUCCESS_SCORE}
        with self._pool.connection() as connection:
            cursor = connection.cursor(row_factory=class_row(RunResult))
            results: list[RunResult] = cursor.execute(_RESULTS, params).fetchall()
        return results
