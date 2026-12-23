"""Small recorder for agent code. It emits standard OpenTelemetry GenAI spans over OTLP/HTTP.

Recording never breaks the agent: exports happen in the background and export errors are logged.
"""

import functools
import hmac
import inspect
import json
import os
import secrets
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from typing import Any, ParamSpec, TypeVar, cast

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http import Compression
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.trace import Span, Status, StatusCode

from agent_flight_recorder import semconv

P = ParamSpec("P")
R = TypeVar("R")
EXPORT_TIMEOUT_S = 10


def _to_text(value: Any) -> str:
    return value if isinstance(value, str) else json.dumps(value, default=str)


class Run:
    """The agent run in progress."""

    def __init__(self, span: Span) -> None:
        self._span = span

    def score(self, value: float, name: str = "task_success") -> None:
        """Record how good the answer was; the gate treats 0.5 and above as success."""
        self._span.add_event(
            semconv.EVALUATION_EVENT,
            {semconv.EVALUATION_NAME: name, semconv.EVALUATION_SCORE: float(value)},
        )


class ModelCall:
    """One call to a language model."""

    def __init__(self, span: Span) -> None:
        self._span = span

    def usage(self, *, input_tokens: int, output_tokens: int, cached_tokens: int = 0) -> None:
        """`cached_tokens` is the part of `input_tokens` that came from the prompt cache."""
        self._span.set_attributes(
            {
                semconv.INPUT_TOKENS: input_tokens,
                semconv.OUTPUT_TOKENS: output_tokens,
                semconv.CACHED_TOKENS: cached_tokens,
            }
        )


class Recorder:
    """Create one per agent version and process; call `close()` before the process ends."""

    def __init__(
        self,
        *,
        agent_name: str,
        agent_version: str,
        url: str | None = None,
        api_key: str | None = None,
        capture_content: bool = True,
        exporter: SpanExporter | None = None,
        clock: Callable[[], int] = time.time_ns,
    ) -> None:
        """`url` and `api_key` default to AFR_URL and AFR_INGEST_KEY."""
        self._agent = {semconv.AGENT_NAME: agent_name, semconv.AGENT_VERSION: agent_version}
        self._capture_content = capture_content
        self._clock = clock
        self._fingerprint_key = secrets.token_bytes(32)
        self._exporter = _CountingExporter(exporter or _http_exporter(url, api_key))
        self._provider = TracerProvider(resource=Resource.create({"service.name": agent_name}))
        self._provider.add_span_processor(BatchSpanProcessor(self._exporter))
        self._tracer = self._provider.get_tracer("agent_flight_recorder")

    @contextmanager
    def run(self, *, scenario_id: str | None = None, trial: int | None = None) -> Iterator[Run]:
        """Record one agent run. `scenario_id` and `trial` make it usable by the release gate."""
        attributes: dict[str, Any] = {semconv.OPERATION: semconv.OP_AGENT, **self._agent}
        if scenario_id is not None:
            attributes[semconv.SCENARIO_ID] = scenario_id
        if trial is not None:
            attributes[semconv.TRIAL] = trial
        name = f"{semconv.OP_AGENT} {self._agent[semconv.AGENT_NAME]}"
        with self._span(name, attributes) as span:
            yield Run(span)

    @contextmanager
    def model_call(self, provider: str, model: str) -> Iterator[ModelCall]:
        attributes = {
            semconv.OPERATION: semconv.OP_CHAT,
            semconv.PROVIDER: provider,
            semconv.REQUEST_MODEL: model,
        }
        with self._span(f"{semconv.OP_CHAT} {model}", attributes) as span:
            yield ModelCall(span)

    def tool(self, function: Callable[P, R]) -> Callable[P, R]:
        """Decorator that records each call of a normal or async tool function."""
        signature = inspect.signature(function)
        name = getattr(function, "__name__", "tool")

        def start(args: Any, kwargs: Any) -> Any:
            attributes: dict[str, Any] = {
                semconv.OPERATION: semconv.OP_TOOL,
                semconv.TOOL_NAME: name,
            }
            bound = signature.bind(*args, **kwargs)
            bound.apply_defaults()
            arguments = _to_text(dict(bound.arguments))
            if self._capture_content:
                attributes[semconv.TOOL_ARGUMENTS] = arguments
            else:
                # Enough to see the same call repeated, useless for finding out what was sent.
                digest = hmac.new(self._fingerprint_key, arguments.encode(), "sha256")
                attributes[semconv.TOOL_FINGERPRINT] = digest.hexdigest()
            return self._span(f"{semconv.OP_TOOL} {name}", attributes)

        def finish(span: Span, result: Any) -> Any:
            if self._capture_content:
                span.set_attribute(semconv.TOOL_RESULT, _to_text(result))
            return result

        if inspect.iscoroutinefunction(function):

            @functools.wraps(function)
            async def async_wrapper(*args: P.args, **kwargs: P.kwargs) -> Any:
                with start(args, kwargs) as span:
                    return finish(span, await function(*args, **kwargs))

            return cast(Callable[P, R], async_wrapper)

        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            with start(args, kwargs) as span:
                return cast(R, finish(span, function(*args, **kwargs)))

        return wrapper

    @property
    def lost_spans(self) -> int:
        """Spans the server did not accept. Recording never breaks the agent, so check this."""
        return self._exporter.lost

    def flush(self) -> None:
        """Send everything recorded so far."""
        self._provider.force_flush()

    def close(self) -> None:
        self._provider.shutdown()

    @contextmanager
    def _span(self, name: str, attributes: Mapping[str, Any]) -> Iterator[Span]:
        span = self._tracer.start_span(name, attributes=attributes, start_time=self._clock())
        try:
            with trace.use_span(span, record_exception=False, set_status_on_exception=False):
                yield span
        except BaseException as error:
            span.set_attribute(semconv.ERROR_TYPE, type(error).__name__)
            span.set_status(Status(StatusCode.ERROR, str(error)))
            raise
        finally:
            span.end(self._clock())


class _CountingExporter(SpanExporter):
    """Passes spans on and counts the ones that could not be delivered."""

    def __init__(self, inner: SpanExporter) -> None:
        self._inner = inner
        self.lost = 0

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        result = self._inner.export(spans)
        if result is not SpanExportResult.SUCCESS:
            self.lost += len(spans)
        return result

    def shutdown(self) -> None:
        self._inner.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        return self._inner.force_flush(timeout_millis)


def _http_exporter(url: str | None, api_key: str | None) -> SpanExporter:
    base = url or os.environ.get("AFR_URL")
    key = api_key or os.environ.get("AFR_INGEST_KEY")
    if not base or not key:
        raise ValueError("pass url and api_key, or set AFR_URL and AFR_INGEST_KEY")
    return OTLPSpanExporter(
        endpoint=f"{base.rstrip('/')}/v1/traces",
        headers={"authorization": f"Bearer {key}"},
        timeout=EXPORT_TIMEOUT_S,
        compression=Compression.Gzip,
    )
