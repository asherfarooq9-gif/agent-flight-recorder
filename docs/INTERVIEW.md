# Ten likely interview questions

Short answers in plain English, each with the file to open.

### 1. What does this project do, in one breath?

It records every step an AI agent takes, points out runs that went wrong, and stops a release when the
new agent version is worse than the current one. The full path is shown by one test:
[`tests/test_demo_and_cli.py`](../tests/test_demo_and_cli.py).

### 2. Why build on OpenTelemetry instead of your own format?

Any agent that already sends OpenTelemetry traces can use the server without new code, and the small
Python SDK is only a convenience. The `gen_ai.*` names are still marked "Development" by OpenTelemetry,
so they can change. All of them live in one file:
[`semconv.py`](../src/agent_flight_recorder/semconv.py).

### 3. How does the gate decide that a version is worse?

Both versions run the same scenarios. For each scenario I take the difference, then compute a 90%
interval for the average difference. If the whole interval is inside the allowed margin, the version
passes. If the whole interval is beyond the margin, it is a regression. Anything between is undecided and
also blocks. "We saw no significant difference" is not enough, because a tiny test never sees one. See
[`gate.py`](../src/agent_flight_recorder/gate.py).

### 4. How do you know the statistics work?

I simulated 2,000 releases for each size of true change, for all four measures. A version whose harm is
exactly at a margin should pass 5% of the time by design; it passed 5.0% to 6.4%. An equivalent version
was not passed in 0.4% of cases. A smaller version of the same check runs in CI with a fixed seed. See
[`calibrate_gate.py`](../scripts/calibrate_gate.py) and
[`gate_calibration.json`](../reports/gate_calibration.json).

### 5. What happens if the gate has too little data?

It answers "inconclusive" and exits with 2, which also blocks. Missing runs, runs without a known price
and fewer than 40 shared scenarios all end there. A gate that passes when data is missing is worse than
no gate. See [`gate.py`](../src/agent_flight_recorder/gate.py) and
[`cli.py`](../src/agent_flight_recorder/cli.py).

### 6. How do you handle the same trace arriving twice?

Clients retry, so it will happen. The primary key makes a second copy of a span a no-op, and the run
summary is recomputed from the stored spans in the same transaction. Adding to counters would count
retries twice. See [`store.py`](../src/agent_flight_recorder/server/store.py).

### 7. How do you keep secrets and personal data out?

Text is redacted before it reaches the database, and cut to length only after that, so half a card number
cannot slip through. Only the first 16,384 characters of a value are read, so a huge
value cannot keep the server busy. Patterns find emails, cards, phone numbers and common key formats. They do not find
names or addresses. See [`redact.py`](../src/agent_flight_recorder/server/redact.py).

### 8. If arguments are redacted, how can you still see loops?

Before redaction the server makes a keyed fingerprint (HMAC) of the raw arguments. Equal arguments give
equal fingerprints. A plain hash would let someone guess short values such as order numbers. See
[`otlp.py`](../src/agent_flight_recorder/server/otlp.py) and
[`detectors.py`](../src/agent_flight_recorder/server/detectors.py).

### 9. Why daily partitions?

Old data has to go. Dropping one day took 0.8 ms in my test, deleting the same rows took 63 ms and leaves
dead rows behind for vacuum. The measurements, with and without each index, are in
[`explain.md`](../reports/explain.md). The schema is
[`0001_runs_and_spans.sql`](../src/agent_flight_recorder/server/migrations/0001_runs_and_spans.sql).

### 10. What breaks first when traffic grows?

Very long runs: every new batch re-reads all spans of that run to rebuild its summary. After that, the
single PostgreSQL writer. When too many batches arrive at once the server answers 503 with `Retry-After`
rather than running out of memory. I would first move the summary to a short queue. See
[`ingest.py`](../src/agent_flight_recorder/server/ingest.py).
