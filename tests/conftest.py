import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest
import uvicorn
from fastapi.testclient import TestClient

from agent_flight_recorder.server.app import create_app
from agent_flight_recorder.server.config import Settings
from agent_flight_recorder.server.db import migrate

INGEST_KEY = "test-ingest-key-0123456789"
READ_KEY = "test-read-key-0123456789"
ROOT = Path(__file__).parent.parent


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """A real PostgreSQL: the CI service when TEST_DATABASE_URL is set, else a local pgserver."""
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    import pgserver

    server = pgserver.get_server(ROOT / ".pgdata", cleanup_mode="stop")
    try:
        yield server.get_uri()
    finally:
        server.cleanup()


@pytest.fixture
def clean_database(database_url: str) -> str:
    with psycopg.connect(database_url, autocommit=True) as connection:
        connection.execute("DROP SCHEMA public CASCADE")
        connection.execute("CREATE SCHEMA public")
    migrate(database_url)
    return database_url


@pytest.fixture
def settings(clean_database: str) -> Settings:
    return Settings(
        database_url=clean_database,
        ingest_key=INGEST_KEY,
        read_key=READ_KEY,
        signature_key="test-signature-key-0123456789",
        max_body_bytes=200_000,
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.fixture
def server(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    config = uvicorn.Config(
        create_app(settings.model_copy(update={"max_body_bytes": 4_000_000})),
        port=port,
        log_level="warning",
    )
    running = uvicorn.Server(config)
    thread = threading.Thread(target=running.run)
    thread.start()
    while not running.started:
        time.sleep(0.02)
    monkeypatch.setenv("AFR_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("AFR_INGEST_KEY", INGEST_KEY)
    monkeypatch.setenv("AFR_READ_KEY", READ_KEY)
    yield f"http://127.0.0.1:{port}"
    running.should_exit = True
    thread.join()
