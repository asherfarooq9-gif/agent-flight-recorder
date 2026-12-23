"""Read API used by the dashboard and the release gate."""

from collections.abc import Callable
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel

from agent_flight_recorder.gate import Policy, Report, RunResult, evaluate
from agent_flight_recorder.server.queries import (
    InvalidCursor,
    RunDetail,
    RunPage,
    RunReader,
    RunStatus,
    VersionView,
)
from agent_flight_recorder.server.security import bearer, is_key

Name = Annotated[str, Query(min_length=1, max_length=200)]
OptionalName = Annotated[str | None, Query(min_length=1, max_length=200)]
TraceId = Annotated[str, Path(pattern="^[0-9a-f]{32}$")]


class Versions(BaseModel):
    items: list[VersionView]


class Results(BaseModel):
    items: list[RunResult]


def require_key(expected: str) -> Callable[..., None]:
    def check(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> None:
        if not is_key(credentials, expected):
            raise HTTPException(
                401, "missing or wrong read key", headers={"www-authenticate": "Bearer"}
            )

    return check


def read_router(reader: RunReader, read_key: str) -> APIRouter:
    # Plain `def` routes: FastAPI runs them in worker threads, so the blocking driver is fine.
    router = APIRouter(prefix="/api", tags=["read"], dependencies=[Depends(require_key(read_key))])

    @router.get("/runs")
    def list_runs(
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        cursor: Annotated[str | None, Query(max_length=200)] = None,
        agent: OptionalName = None,
        version: OptionalName = None,
        status: RunStatus | None = None,
        flagged: bool = False,
    ) -> RunPage:
        try:
            return reader.list_runs(
                limit=limit,
                cursor=cursor,
                agent=agent,
                version=version,
                status=status,
                is_flagged=flagged,
            )
        except InvalidCursor as error:
            raise HTTPException(422, str(error)) from error

    @router.get("/runs/{trace_id}")
    def get_run(trace_id: TraceId) -> RunDetail:
        if (detail := reader.get_run(trace_id)) is None:
            raise HTTPException(404, "run not found")
        return detail

    @router.get("/versions")
    def list_versions() -> Versions:
        return Versions(items=reader.list_versions())

    @router.get("/results")
    def results(agent: Name, version: Name) -> Results:
        return Results(items=reader.results(agent, version))

    @router.get("/compare")
    def compare(agent: Name, baseline: Name, candidate: Name) -> Report:
        return _compare(reader, agent, baseline, candidate)

    return router


def _compare(reader: RunReader, agent: str, baseline: str, candidate: str) -> Report:
    if baseline == candidate:
        raise HTTPException(422, "baseline and candidate are the same version")
    before, after = reader.results(agent, baseline), reader.results(agent, candidate)
    for version, runs in ((baseline, before), (candidate, after)):
        if not runs:
            raise HTTPException(404, f"no scored runs for {agent} {version}")
    return evaluate(before, after, Policy())
