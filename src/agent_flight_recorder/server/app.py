"""Builds the web app: ingest, read API, health, metrics and the static dashboard."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import psycopg
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from psycopg_pool import ConnectionPool

from agent_flight_recorder.server.api import read_router
from agent_flight_recorder.server.config import Settings
from agent_flight_recorder.server.db import maintain
from agent_flight_recorder.server.detectors import Budget
from agent_flight_recorder.server.ingest import RETRY_AFTER_S, IngestEndpoint
from agent_flight_recorder.server.metrics import Metrics
from agent_flight_recorder.server.otlp import Mapper
from agent_flight_recorder.server.pricing import PriceTable
from agent_flight_recorder.server.queries import RunReader
from agent_flight_recorder.server.store import Pool, SpanStore

log = logging.getLogger(__name__)
MAINTENANCE_INTERVAL_S = 3600
SECURITY_HEADERS = {
    "content-security-policy": "default-src 'self'; frame-ancestors 'none'; base-uri 'none'",
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
}


def _create_pool(settings: Settings) -> Pool:
    timeout_ms = int(settings.database_timeout_s * 1000)
    return ConnectionPool(
        settings.database_url,
        min_size=1,
        max_size=settings.database_pool_size,
        timeout=settings.database_timeout_s,
        kwargs={
            "autocommit": True,  # so that `connection.transaction()` marks the real boundaries
            "connect_timeout": 5,
            "options": f"-c statement_timeout={timeout_ms} -c lock_timeout={timeout_ms}",
        },
        check=ConnectionPool.check_connection,
        open=False,
    )


async def _maintain_forever(
    pool: Pool, retention: timedelta, metrics: Metrics, stop: asyncio.Event
) -> None:
    def run_once() -> list[str]:
        with pool.connection() as connection:
            return maintain(connection, datetime.now(UTC), retention)

    while not stop.is_set():
        try:
            dropped = await asyncio.to_thread(run_once)
            metrics.maintenance_last_success.set_to_current_time()
            log.info("maintenance done", extra={"dropped_partitions": dropped})
        except Exception:  # a bug here must not end retention for good
            metrics.maintenance_failures.inc()
            log.exception("maintenance failed, will retry")
        try:
            await asyncio.wait_for(stop.wait(), MAINTENANCE_INTERVAL_S)
        except TimeoutError:
            continue


def create_app(settings: Settings) -> FastAPI:
    pool = _create_pool(settings)
    metrics = Metrics()
    retention = timedelta(days=settings.retention_days)
    budget = Budget(settings.budget_cost_usd, settings.budget_tokens, settings.budget_steps)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        pool.open(wait=False)  # start even when the database is down; /readyz reports it
        stop = asyncio.Event()
        task = asyncio.create_task(_maintain_forever(pool, retention, metrics, stop))
        yield
        stop.set()
        await task
        await asyncio.to_thread(pool.close)

    app = FastAPI(title="Agent Flight Recorder", version="0.1.0", lifespan=lifespan)
    ingest = IngestEndpoint(
        key=settings.ingest_key.get_secret_value(),
        store=SpanStore(pool, budget),
        mapper=Mapper(
            PriceTable.load(settings.price_table),
            settings.signature_key.get_secret_value().encode(),
            retention,
        ),
        metrics=metrics,
        max_body_bytes=settings.max_body_bytes,
        max_concurrent=settings.max_concurrent_ingest,
    )
    app.include_router(ingest.router)
    app.include_router(read_router(RunReader(pool), settings.read_key.get_secret_value()))
    _add_operations(app, pool, metrics)
    if settings.web_dir:
        app.mount("/", StaticFiles(directory=settings.web_dir, html=True), name="dashboard")
    return app


def _add_operations(app: FastAPI, pool: Pool, metrics: Metrics) -> None:
    @app.middleware("http")
    async def add_security_headers(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path not in ("/docs", "/redoc"):  # their page needs outside scripts
            response.headers.update(SECURITY_HEADERS)
        return response

    @app.exception_handler(psycopg.OperationalError)
    async def database_unavailable(_: Request, error: psycopg.OperationalError) -> JSONResponse:
        log.warning("read failed: database unavailable", extra={"error": str(error)})
        return JSONResponse(
            {"detail": "storage is unavailable, retry later"}, 503, {"retry-after": RETRY_AFTER_S}
        )

    @app.get("/healthz", tags=["operations"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", tags=["operations"])
    def readyz() -> dict[str, str]:
        with pool.connection() as connection:
            connection.execute("SELECT 1 FROM runs LIMIT 1")
        return {"status": "ready"}

    @app.get("/metrics", tags=["operations"])
    def prometheus() -> Response:
        return Response(generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST)
