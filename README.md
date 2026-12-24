# Agent flight recorder

AI agents fail in ways a normal log hides: they repeat the same call, retry a broken tool, or get slowly
worse with each release. This project records every step of every run and blocks a release when the new
agent version is measurably worse than the current one.

> **Everything measured here uses synthetic data.** The demo agent is a small rule-based program with
> seeded randomness and a simulated clock. No language model is called, and its model name, prices and
> durations are made up. The software around it is real: OpenTelemetry over HTTP, PostgreSQL, a browser.

![Comparison page: version 2.0.0 is blocked](docs/dashboard-compare.png)

## Status

**What I ran:**

- Lint, type check, Python and web tests, dependency security checks, and a scan for secrets.
- The full stack in GitHub Actions: the proof twice on the same database, the dashboard in a real browser (Chromium), and recovery after the database is lost.
- An ingest speed measurement on a small shared machine.

**What I did not run:**

- No real language model. The demo agent is a scripted program.
- No more than one server process, and no long-term use.
- No browser other than Chromium.

**What still needs real data or real keys:**

- A real agent with a real model and its API key, to see how the release gate behaves on real failures.

## Measured result

Each version ran the same 48 scenarios five times, 240 runs per version.

| Compared with version 1.0.0 | 1.1.0, an equivalent rewrite | 2.0.0, made worse on purpose |
|---|---:|---:|
| Success, 94.6% before | 93.3% | 68.8% |
| 90% interval of the change, limit -10 points | -4.8 to +2.3 points | -36.5 to -15.2 points |
| Runs with a loop or repeated error, 0% before | 0% | 22.5% |
| Gate decision | **passes**, exit code 0 | **blocked**, exit code 1 |

| Number | Command | Raw output | It shows | It does not show |
|---|---|---|---|---|
| The table above | `uv run python scripts/prove.py` | [equivalent](reports/gate_equivalent.json), [worse](reports/gate_worse.json) | The whole path works over HTTP and PostgreSQL, and the gate separates these two versions | That it would catch every real regression. The worse version was built to be clearly worse |
| 4,256 and 2,820 spans stored per second in two CI runs of the same code; 95% of batches of 512 spans finished within 595 ms and 944 ms | `uv run python scripts/bench_ingest.py` | [first run](reports/ingest_benchmark.json), [second run](reports/ingest_benchmark_run2.json) | One server process on a 2-CPU GitHub runner that also ran the database and the load generator. All 102,400 spans were counted in the database each time | A dependable speed. Shared runners differ a lot, so read it as "a few thousand per second". Not behaviour over hours |
| An equivalent version is not passed in 0.4% of cases. A version exactly at a margin passes 5.0% to 6.4% of the time, depending on the measure; designed for 5%. At twice the margin it never passed | `uv run python scripts/calibrate_gate.py` | [calibration](reports/gate_calibration.json) | How often the whole gate, with its default margins, errs on all four measures, in 2,000 simulated releases per row | Error rates for your agent, whose failures and noise may be spread differently |
| Index and partition timings | `uv run python scripts/explain_indexes.py` | [query plans](reports/explain.md) | Each index is used and helps, on 480,000 synthetic spans on a Windows PC with a warm cache | Timings for larger tables or cold disks |

The commands write to `out/`, which Git ignores, so your runs never replace the committed evidence.

CI runs the proof twice on the same database and requires all runs to be new, so old data cannot carry it.
[`tests/test_proof.py`](tests/test_proof.py) then breaks redaction, recording and the gate one at a time and
checks that the proof fails and names the broken part. A small fixed-seed calibration also runs in CI and
fails when the error rates drift: [`tests/test_calibration.py`](tests/test_calibration.py).

![Timeline of one run that kept repeating the same lookup](docs/dashboard-run.png)

## How it works

```mermaid
flowchart LR
    agent[Your agent<br/>SDK or any OpenTelemetry exporter] -->|OTLP over HTTP,<br/>ingest key| ingest
    subgraph server[Server, FastAPI]
        ingest[Check size and format] --> redact[Redact secrets<br/>and personal data]
        redact --> price[Price each model call]
        price --> store[Store spans, rebuild the run summary,<br/>look for failures]
        api[Read API]
    end
    store -->|one transaction| db[(PostgreSQL<br/>one partition per day)]
    db --> api
    api -->|read key| web[Dashboard, React]
    api -->|read key| gate[Release gate<br/>command line]
    gate -->|exit code 0, 1 or 2| ci[Your CI]
```

- **Recording.** `POST /v1/traces` accepts standard OTLP, as protobuf or JSON, using the OpenTelemetry
  `gen_ai.*` names. The Python SDK adds a `run()` block, a `model_call()` block and a `@tool` decorator.
- **Failure detection.** Three rules: the same call or short cycle of calls three times in a row, the
  same tool failing three times in a row, and a run over its cost, token or step budget.
- **Cost.** Each model call is priced from a versioned table, and the version is stored with the cost.
  A model that is not in the table has an unknown cost, never a zero.
- **Release gate.** `afr gate` compares two versions on success, runs with findings, cost and duration.

## Quick start

Needs Docker, and [uv](https://docs.astral.sh/uv/) for the command line tool.

```bash
cp .env.example .env              # fake keys, good enough for a local trial
docker compose up --build --wait server
uv sync --all-extras
set -a; . ./.env; set +a

uv run python scripts/prove.py    # the whole proof, or step by step:
uv run afr demo-suite --agent-version 1.0.0
uv run afr demo-suite --agent-version 1.1.0
uv run afr demo-suite --agent-version 2.0.0
uv run afr gate --agent support-desk --baseline 1.0.0 --candidate 1.1.0; echo $?   # 0, passes
uv run afr gate --agent support-desk --baseline 1.0.0 --candidate 2.0.0; echo $?   # 1, blocked
```

Then open <http://127.0.0.1:8000> and enter the `AFR_READ_KEY` from `.env`.

Record your own agent:

```python
from agent_flight_recorder import Recorder

recorder = Recorder(agent_name="helpdesk", agent_version="3.2.0")  # reads AFR_URL, AFR_INGEST_KEY


@recorder.tool
def lookup_order(order_id: str) -> dict: ...


with recorder.run(scenario_id="refund-late-order", trial=0) as run:
    ...
    run.score(1.0)
recorder.close()
```

Set your own prices with `AFR_PRICE_TABLE`, in the format of
[`prices.json`](src/agent_flight_recorder/server/prices.json). The packaged table only prices the made-up
demo model.

## The gate's rule

Both versions must have run the same scenarios. For each measure the gate computes a 90% interval for the
average paired difference. Each end of it is a 95% bound on its own, so a version whose true harm is
exactly at the margin should pass 5% of the time.

| Exit code | Meaning | When |
|---:|---|---|
| 0 | pass | every interval lies fully inside its allowed margin |
| 1 | regression | for some measure the whole interval is beyond the allowed margin |
| 2 | inconclusive | an interval reaches across a margin, or data is too little or incomplete |
| 3 | error | wrong arguments, server not reachable |

Everything except 0 stops a CI job. Default margins: 10 points for success and for runs with findings,
15% for cost, 25% for duration. All can be changed on the command line.
The dashboard always applies the defaults and shows them, so it can disagree with a gate started with
other margins.

## When things go wrong

| What fails | What happens |
|---|---|
| A client sends a batch twice | The second copy changes nothing |
| Spans arrive late or out of order | The run is marked incomplete, then its summary is rebuilt |
| The database is down | `/readyz` and ingest answer 503, OpenTelemetry clients retry, and the server recovers without a restart. CI stops the database to prove it |
| Too many batches at once | 503 with `Retry-After`, so memory stays bounded |
| A batch is too large or malformed | 413 or 400, nothing is stored |
| The recorder cannot deliver spans | The agent keeps running. `recorder.lost_spans` says how many were lost |
| The server is stopped | It finishes requests in flight for up to 10 seconds |

## Design decisions

| Decision | Rejected alternative | Why |
|---|---|---|
| Prove "not worse by more than a margin" | "No significant difference" | With little data nothing is significant, so bad versions would pass |
| Paired t-interval on scenario averages | Bootstrap | Same answer every time for the same data, no random seed to argue about |
| Daily partitions, drop old days | `DELETE` old rows | Dropping a day took 0.8 ms, deleting it 63 ms ([measured](reports/explain.md)) |
| Rebuild the run summary from its spans | Add to counters | Counters count a retried batch twice |
| Redact before storing, fingerprint arguments with a secret key | Plain hash | Short values such as order numbers can be guessed from a plain hash |
| Plain SQL migrations with a lock and checksums | An ORM and Alembic | One schema and few queries, and partitions need raw SQL anyway |
| Synchronous database driver in worker threads | Async driver | Simpler code, and PostgreSQL is the limit, not the threads |
| Separate keys for writing and reading | One key | An agent's key cannot read other runs |
| The application owns its database but is not a superuser | The default `postgres` role | A break-in stays inside one database. It still owns its tables, because it creates and drops partitions |

Index choices and their measured effect are in [`reports/explain.md`](reports/explain.md).

## Limits

- Redaction uses patterns. It finds emails, card numbers, phone numbers and common key formats. It does
  **not** find names or addresses, and it can be evaded by zero-width characters, URL encoding or base64
  inside a value. Use `Recorder(capture_content=False)` if inputs must never leave. Loops are then still
  found, through a fingerprint made with a random key that stays in the agent.
- Of one text value only the first 16,384 characters are read and at most 8,192 are kept. A request full
  of many values still costs CPU time in proportion to its size.
- An agent that polls the same tool on purpose is reported as a loop.
- The gate prefers blocking. In simulation a true 5-point drop in success, half the allowed margin, was
  still undecided and so blocked 36% of the time. A true 15-point drop was blocked 99.9% of the time, but
  called a regression in only 52% and undecided in the rest ([data](reports/gate_calibration.json)). More
  trials per scenario narrow the interval.
- The OpenTelemetry `gen_ai.*` names are still marked "Development" and may change.
- Each new batch re-reads the whole run, so runs with many thousands of steps get slower to record. The
  dashboard shows the first 2,000 steps.
- Running the same scenario and trial again replaces the earlier result in a comparison. Someone who
  reruns a bad version until it passes will get a pass; the gate does not count attempts.
- No user accounts, no TLS and no limit per client. `/metrics`, `/docs` and the health checks need no
  key. Put the server behind a proxy that restricts them.
- **Not tested:** a real language model, more than one server process, long-term production use, and any
  browser other than Chromium.

## Development

```bash
uv sync --all-extras && uv run ruff check . && uv run mypy && uv run pytest
cd web && npm ci && npm run typecheck && npm run lint && npm test && npm run build
```

On Windows the Python tests start their own PostgreSQL from the `pgserver` package. Elsewhere, set
`TEST_DATABASE_URL`. The browser tests run in CI, see [`ci.yml`](.github/workflows/ci.yml).
Ten interview questions about this project are answered in [`docs/INTERVIEW.md`](docs/INTERVIEW.md).

MIT licence.
