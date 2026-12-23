/** Mirrors the response models in src/agent_flight_recorder/server/queries.py and gate.py. */

export type RunStatus = "incomplete" | "ok" | "error";
export type Verdict = "pass" | "regression" | "inconclusive";

export interface RunSummary {
  trace_id: string;
  started_at: string;
  agent_name: string | null;
  agent_version: string | null;
  scenario_id: string | null;
  trial: number | null;
  status: RunStatus;
  score: number | null;
  duration_ms: number;
  span_count: number;
  model_calls: number;
  tool_calls: number;
  error_count: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number | null;
  unpriced_calls: number;
  finding_count: number;
}

export interface RunPage {
  items: RunSummary[];
  next_cursor: string | null;
}

export interface Finding {
  detector: string;
  message: string;
  span_ids: string[];
}

export interface SpanView {
  span_id: string;
  parent_span_id: string | null;
  name: string;
  operation: string | null;
  offset_ms: number;
  duration_ms: number;
  is_error: boolean;
  status_message: string | null;
  error_type: string | null;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_tokens: number | null;
  cost_usd: number | null;
  price_version: string | null;
  tool_name: string | null;
  attributes: Record<string, unknown>;
  events: { name: string; time: string; attributes: Record<string, unknown> }[];
}

export interface RunDetail {
  run: RunSummary;
  findings: Finding[];
  spans: SpanView[];
  is_truncated: boolean;
}

export interface AgentVersion {
  agent_name: string;
  agent_version: string;
  runs: number;
  scored_runs: number;
  last_run_at: string;
}

export interface MetricResult {
  name: string;
  baseline: number | null;
  candidate: number | null;
  delta: number | null;
  low: number | null;
  high: number | null;
  limit: number;
  is_relative: boolean;
  verdict: Verdict;
}

export interface GateReport {
  verdict: Verdict;
  scenarios: number;
  metrics: MetricResult[];
  problems: string[];
  policy: { confidence: number; min_scenarios: number };
}
