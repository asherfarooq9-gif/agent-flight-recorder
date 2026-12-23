# What each index buys

PostgreSQL 16.2, 60,000 synthetic runs, 480,000 synthetic spans over 30 daily partitions, warm cache.
Made by `uv run python scripts/explain_indexes.py --out reports/explain.md`.

| Query | Index | With (ms) | Without (ms) |
|---|---|---:|---:|
| Run list, a page in the middle | `runs_recent` | 0.03 | 13.86 |
| Only flagged runs | `runs_flagged` | 0.03 | 1.12 |
| Gate results of one version | `runs_version_results` | 2.62 | 6.95 |
| All spans of one run (all days) | `spans_pkey` | 0.72 | 66.71 |

### Run list, a page in the middle

With `runs_recent`:
```
Limit (actual rows=51 loops=1)
  Buffers: shared hit=5
  ->  Index Scan using runs_recent on runs (actual rows=51 loops=1)
        Index Cond: (ROW(first_span_at, trace_id) < ROW('2026-01-16 00:00:00+00'::timestamp with time zone, 'fffffffffffffffffffffffffffffff
        Buffers: shared hit=5
Planning Time: 0.073 ms
Execution Time: 0.030 ms
```
Without it:
```
Limit (actual rows=51 loops=1)
  Buffers: shared hit=1334
  ->  Sort (actual rows=51 loops=1)
        Sort Method: top-N heapsort  Memory: 51kB
        Buffers: shared hit=1334
        ->  Seq Scan on runs (actual rows=30001 loops=1)
              Filter: (ROW(first_span_at, trace_id) < ROW('2026-01-16 00:00:00+00'::timestamp with time zone, 'fffffffffffffffffffffffffffff
              Rows Removed by Filter: 29999
              Buffers: shared hit=1334
  Buffers: shared hit=5
Planning Time: 0.728 ms
Execution Time: 13.855 ms
```

### Only flagged runs

With `runs_flagged`:
```
Limit (actual rows=51 loops=1)
  Buffers: shared hit=54
  ->  Index Scan using runs_flagged on runs (actual rows=51 loops=1)
        Index Cond: (ROW(first_span_at, trace_id) < ROW('2026-01-16 00:00:00+00'::timestamp with time zone, 'fffffffffffffffffffffffffffffff
        Buffers: shared hit=54
Planning Time: 0.064 ms
Execution Time: 0.034 ms
```
Without it:
```
Limit (actual rows=51 loops=1)
  Buffers: shared hit=115 read=73
  ->  Index Scan using runs_recent on runs (actual rows=51 loops=1)
        Index Cond: (ROW(first_span_at, trace_id) < ROW('2026-01-16 00:00:00+00'::timestamp with time zone, 'fffffffffffffffffffffffffffffff
        Filter: (finding_count > 0)
        Rows Removed by Filter: 4950
        Buffers: shared hit=115 read=73
  Buffers: shared hit=5
Planning Time: 0.546 ms
Execution Time: 1.124 ms
```

### Gate results of one version

With `runs_version_results`:
```
Unique (actual rows=6 loops=1)
  Buffers: shared hit=1349
  ->  Sort (actual rows=1500 loops=1)
        Sort Method: quicksort  Memory: 142kB
        Buffers: shared hit=1349
        ->  Bitmap Heap Scan on runs (actual rows=1500 loops=1)
              Recheck Cond: ((agent_name = 'agent-1'::text) AND (agent_version = 'v1'::text) AND (scenario_id IS NOT NULL) AND (trial IS NOT
              Heap Blocks: exact=1333
              Buffers: shared hit=1349
              ->  Bitmap Index Scan on runs_version_results (actual rows=1500 loops=1)
                    Index Cond: ((agent_name = 'agent-1'::text) AND (agent_version = 'v1'::text) AND (scenario_id IS NOT NULL) AND (trial IS
                    Buffers: shared hit=16
Planning Time: 0.069 ms
Execution Time: 2.615 ms
```
Without it:
```
Unique (actual rows=6 loops=1)
  Buffers: shared hit=1334
  ->  Sort (actual rows=1500 loops=1)
        Sort Method: quicksort  Memory: 142kB
        Buffers: shared hit=1334
        ->  Seq Scan on runs (actual rows=1500 loops=1)
              Filter: ((scenario_id IS NOT NULL) AND (trial IS NOT NULL) AND (agent_name = 'agent-1'::text) AND (agent_version = 'v1'::text)
              Rows Removed by Filter: 58500
              Buffers: shared hit=1334
  Buffers: shared hit=5
Planning Time: 0.616 ms
Execution Time: 6.952 ms
```

### All spans of one run (all days)

With `spans_pkey`:
```
Sort (actual rows=8 loops=1)
  Sort Method: quicksort  Memory: 25kB
  Buffers: shared hit=98
  ->  Append (actual rows=8 loops=1)
        Buffers: shared hit=98
        ->  Bitmap Heap Scan on spans_20260101 spans_1 (actual rows=0 loops=1)
              Recheck Cond: ((trace_id = ANY ('{98272a513b7e9c569b6f3640d5407d8c}'::text[])) AND (start_time >= '2026-01-01 00:00:00+00'::ti
              Buffers: shared hit=3
              ->  Bitmap Index Scan on spans_20260101_pkey (actual rows=0 loops=1)
                    Index Cond: ((trace_id = ANY ('{98272a513b7e9c569b6f3640d5407d8c}'::text[])) AND (start_time >= '2026-01-01 00:00:00+00'
                    Buffers: shared hit=3
        ->  Bitmap Heap Scan on spans_20260102 spans_2 (actual rows=0 loops=1)
              Recheck Cond: ((trace_id = ANY ('{98272a513b7e9c569b6f3640d5407d8c}'::text[])) AND (start_time >= '2026-01-01 00:00:00+00'::ti
              Buffers: shared hit=3
  ...
```
Without it:
```
Gather Merge (actual rows=8 loops=1)
  Workers Planned: 2
  Workers Launched: 2
  Buffers: shared hit=8022
  ->  Sort (actual rows=3 loops=3)
        Sort Method: quicksort  Memory: 25kB
        Buffers: shared hit=8022
        Worker 0:  Sort Method: quicksort  Memory: 25kB
        Worker 1:  Sort Method: quicksort  Memory: 25kB
        ->  Parallel Append (actual rows=3 loops=3)
              Buffers: shared hit=7890
              ->  Parallel Seq Scan on spans_20260101 spans_1 (actual rows=0 loops=1)
                    Filter: ((trace_id = ANY ('{98272a513b7e9c569b6f3640d5407d8c}'::text[])) AND (start_time >= '2026-01-01 00:00:00+00'::ti
                    Rows Removed by Filter: 16000
  ...
```

### Removing one day of spans

`DELETE`: 63.0 ms. `DROP TABLE` of the partition: 0.8 ms.
`DELETE` also leaves dead rows for vacuum to clean; dropping a partition does not.
