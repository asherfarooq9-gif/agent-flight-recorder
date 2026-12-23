"""Measure ingest throughput over real HTTP into real PostgreSQL.

    uv run python scripts/bench_ingest.py

Needs a running server: AFR_URL and AFR_INGEST_KEY. The load generator shares the machine with the
server and the database, so this is a lower bound for that machine.
"""

import argparse
import gzip
import json
import os
import platform
import re
import secrets
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

SPANS_PER_RUN = 8


def build_batch(runs: int) -> bytes:
    message = ExportTraceServiceRequest()
    spans = message.resource_spans.add().scope_spans.add().spans
    now = time.time_ns() - 60_000_000_000
    for _ in range(runs):
        trace_id, root_id = secrets.token_bytes(16), secrets.token_bytes(8)
        for index in range(SPANS_PER_RUN):
            is_root, is_tool = index == 0, index % 2 == 0
            attributes: dict[str, str | int] = (
                {
                    "gen_ai.operation.name": "invoke_agent",
                    "gen_ai.agent.name": "benchmark",
                    "gen_ai.agent.version": "1",
                }
                if is_root
                else {
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": "search",
                    "gen_ai.tool.call.arguments": json.dumps({"q": index, "to": "a@example.com"}),
                    "gen_ai.tool.call.result": "result text " * 20,
                }
                if is_tool
                else {
                    "gen_ai.operation.name": "chat",
                    "gen_ai.provider.name": "demo",
                    "gen_ai.request.model": "planner-1",
                    "gen_ai.usage.input_tokens": 900,
                    "gen_ai.usage.output_tokens": 60,
                }
            )
            span = spans.add(
                trace_id=trace_id,
                span_id=root_id if is_root else secrets.token_bytes(8),
                parent_span_id=b"" if is_root else root_id,
                name="benchmark",
                start_time_unix_nano=now + index * 1_000_000,
                end_time_unix_nano=now + index * 1_000_000 + 900_000,
            )
            for key, value in attributes.items():
                item = span.attributes.add(key=key)
                if isinstance(value, int):
                    item.value.int_value = value
                else:
                    item.value.string_value = value
    return gzip.compress(message.SerializeToString())


def stored_spans(client: httpx.Client) -> int:
    match = re.search(r'afr_spans_total\{outcome="stored"\} (\S+)', client.get("/metrics").text)
    return int(float(match[1])) if match else 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--batches", type=int, default=200)
    parser.add_argument("--runs-per-batch", type=int, default=64)
    parser.add_argument("--clients", type=int, default=4)
    parser.add_argument("--out", type=Path, default=Path("out/ingest_benchmark.json"))
    args = parser.parse_args()
    bodies = [build_batch(args.runs_per_batch) for _ in range(args.batches)]
    headers = {
        "authorization": f"Bearer {os.environ['AFR_INGEST_KEY']}",
        "content-type": "application/x-protobuf",
        "content-encoding": "gzip",
    }
    with httpx.Client(base_url=os.environ["AFR_URL"], timeout=60) as client:

        def send(body: bytes) -> float:
            started = time.perf_counter()
            client.post("/v1/traces", content=body, headers=headers).raise_for_status()
            return (time.perf_counter() - started) * 1000

        before = stored_spans(client)
        started = time.perf_counter()
        with ThreadPoolExecutor(args.clients) as pool:
            latencies = list(pool.map(send, bodies))
        seconds = time.perf_counter() - started
        stored = stored_spans(client) - before

    sent = args.batches * args.runs_per_batch * SPANS_PER_RUN
    cuts = statistics.quantiles(latencies, n=100)
    report = {
        "spans_sent": sent,
        "spans_stored": stored,
        "spans_per_batch": args.runs_per_batch * SPANS_PER_RUN,
        "clients": args.clients,
        "seconds": round(seconds, 2),
        "spans_per_second": round(sent / seconds),
        "batch_latency_ms": {f"p{p}": round(cuts[p - 1], 1) for p in (50, 95, 99)},
        "machine": f"{platform.system()} {platform.machine()}, {os.cpu_count()} CPUs",
        "where": os.environ.get("GITHUB_RUN_ID", "local"),
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, indent=2))
    if stored != sent:
        raise SystemExit(f"lost spans: sent {sent}, stored {stored}")


if __name__ == "__main__":
    main()
