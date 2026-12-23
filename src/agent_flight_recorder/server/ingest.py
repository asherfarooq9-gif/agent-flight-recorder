"""POST /v1/traces: the OTLP/HTTP endpoint."""

import logging
import zlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from time import perf_counter
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.security import HTTPAuthorizationCredentials
from google.protobuf import json_format
from google.protobuf.message import Message
from google.rpc.status_pb2 import Status
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceResponse

from agent_flight_recorder.server.metrics import Metrics
from agent_flight_recorder.server.otlp import (
    JSON,
    PROTOBUF,
    InvalidPayload,
    Mapper,
    UnsupportedContentType,
    decode,
)
from agent_flight_recorder.server.security import bearer, is_key
from agent_flight_recorder.server.store import SpanStore

log = logging.getLogger(__name__)
RETRY_AFTER_S = "2"
_RPC_CODES = {400: 3, 401: 16, 413: 3, 415: 3, 503: 14}  # HTTP status -> google.rpc.Code


class RefusedRequest(Exception):
    """Ends an export with an OTLP error reply."""

    def __init__(self, status: int, reason: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.reason = reason


async def _read_body(request: Request, limit: int) -> bytes:
    """Read, and if needed unpack, at most `limit` bytes, so a zip bomb cannot fill memory."""
    encoding = request.headers.get("content-encoding", "identity").lower()
    if encoding not in ("identity", "gzip"):
        raise RefusedRequest(415, "encoding", "content-encoding must be gzip or identity")
    unpack = zlib.decompressobj(wbits=31) if encoding == "gzip" else None
    body = bytearray()
    received = 0
    chunks: AsyncIterator[bytes] = request.stream()
    async for chunk in chunks:
        received += len(chunk)
        try:
            body += unpack.decompress(chunk, limit + 1 - len(body)) if unpack else chunk
        except zlib.error as error:
            raise RefusedRequest(400, "invalid", "body is not valid gzip") from error
        if max(len(body), received) > limit:
            raise RefusedRequest(413, "too_large", f"body is larger than {limit} bytes")
    if unpack and not unpack.eof:
        raise RefusedRequest(400, "invalid", "gzip body is cut short")
    return bytes(body)


def _reply(message: Message, content_type: str, status: int = 200) -> Response:
    """OTLP wants the reply, errors included, in the same encoding as the request."""
    headers = {"retry-after": RETRY_AFTER_S} if status == 503 else None
    if content_type.startswith(JSON):
        return Response(json_format.MessageToJson(message), status, headers, JSON)
    return Response(message.SerializeToString(), status, headers, PROTOBUF)


class IngestEndpoint:
    def __init__(
        self,
        *,
        key: str,
        store: SpanStore,
        mapper: Mapper,
        metrics: Metrics,
        max_body_bytes: int,
        max_concurrent: int,
    ) -> None:
        self._key = key
        self._store = store
        self._mapper = mapper
        self._metrics = metrics
        self._max_body_bytes = max_body_bytes
        self._max_concurrent = max_concurrent
        self._active = 0  # only touched on the event loop, so no lock is needed
        self.router = APIRouter()
        self.router.add_api_route("/v1/traces", self.export, methods=["POST"], tags=["ingest"])

    async def export(
        self,
        request: Request,
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
    ) -> Response:
        content_type = request.headers.get("content-type", "")
        try:
            if not is_key(credentials, self._key):
                raise RefusedRequest(401, "auth", "missing or wrong ingest key")
            result = await self._accept(request, content_type)
        except RefusedRequest as refused:
            self._metrics.refused.labels(reason=refused.reason).inc()
            code = _RPC_CODES[refused.status]
            return _reply(Status(code=code, message=str(refused)), content_type, refused.status)
        return _reply(result, content_type)

    async def _accept(self, request: Request, content_type: str) -> ExportTraceServiceResponse:
        if self._active >= self._max_concurrent:
            raise RefusedRequest(503, "overloaded", "too many exports at once, retry later")
        self._active += 1
        try:
            body = await _read_body(request, self._max_body_bytes)
            return await run_in_threadpool(self._ingest, body, content_type)
        except UnsupportedContentType as error:
            raise RefusedRequest(415, "content_type", str(error)) from error
        except InvalidPayload as error:
            raise RefusedRequest(400, "invalid", str(error)) from error
        except psycopg.OperationalError as error:
            log.warning("ingest failed: database unavailable", extra={"error": str(error)})
            raise RefusedRequest(503, "database", "storage is unavailable, retry later") from error
        finally:
            self._active -= 1

    def _ingest(self, body: bytes, content_type: str) -> ExportTraceServiceResponse:
        started = perf_counter()
        records, rejected = self._mapper.map(decode(body, content_type), datetime.now(UTC))
        stored = self._store.save(records)
        self._metrics.spans.labels(outcome="stored").inc(stored)
        self._metrics.spans.labels(outcome="duplicate").inc(len(records) - stored)
        self._metrics.spans.labels(outcome="rejected").inc(len(rejected))
        self._metrics.ingest_seconds.observe(perf_counter() - started)
        response = ExportTraceServiceResponse()
        if rejected:
            response.partial_success.rejected_spans = len(rejected)
            response.partial_success.error_message = "; ".join(sorted(set(rejected)))
        return response
