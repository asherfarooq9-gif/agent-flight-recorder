import type { AgentVersion, GateReport, RunDetail, RunSummary, SpanView } from "./types";

export function makeRun(changes: Partial<RunSummary> = {}): RunSummary {
  return {
    trace_id: "a".repeat(32),
    started_at: "2026-12-24T10:00:00Z",
    agent_name: "support-desk",
    agent_version: "2.0.0",
    scenario_id: "cancel_open-03",
    trial: 0,
    status: "ok",
    score: 1,
    duration_ms: 3210,
    span_count: 3,
    model_calls: 2,
    tool_calls: 1,
    error_count: 0,
    input_tokens: 1300,
    output_tokens: 90,
    cost_usd: 0.0042,
    unpriced_calls: 0,
    finding_count: 0,
    ...changes,
  };
}

export function makeSpan(changes: Partial<SpanView> = {}): SpanView {
  return {
    span_id: "1".repeat(16),
    parent_span_id: null,
    name: "invoke_agent support-desk",
    operation: "invoke_agent",
    offset_ms: 0,
    duration_ms: 1000,
    is_error: false,
    status_message: null,
    error_type: null,
    model: null,
    input_tokens: null,
    output_tokens: null,
    cached_tokens: null,
    cost_usd: null,
    price_version: null,
    tool_name: null,
    attributes: {},
    events: [],
    ...changes,
  };
}

export const detail: RunDetail = {
  run: makeRun({ finding_count: 1, status: "error" }),
  findings: [{ detector: "loop", message: "lookup_order repeated 3 times", span_ids: ["tool"] }],
  spans: [
    makeSpan({ span_id: "root" }),
    makeSpan({
      span_id: "chat",
      parent_span_id: "root",
      name: "chat planner-1",
      operation: "chat",
      model: "demo/planner-1",
      input_tokens: 600,
      output_tokens: 50,
      cost_usd: 0.002,
      offset_ms: 100,
      duration_ms: 400,
    }),
    makeSpan({
      span_id: "tool",
      parent_span_id: "root",
      name: "execute_tool lookup_order",
      operation: "execute_tool",
      tool_name: "lookup_order",
      is_error: true,
      error_type: "TimeoutError",
      status_message: "lookup_order did not answer",
      offset_ms: 500,
      duration_ms: 250,
      attributes: { "gen_ai.tool.call.arguments": '{"target": "A-1003"}' },
    }),
  ],
  is_truncated: false,
};

export const versions: { items: AgentVersion[] } = {
  items: ["2.0.0", "1.0.0"].map((version) => ({
    agent_name: "support-desk",
    agent_version: version,
    runs: 240,
    scored_runs: 240,
    last_run_at: "2026-12-24T10:00:00Z",
  })),
};

export const report: GateReport = {
  verdict: "regression",
  scenarios: 48,
  problems: [],
  policy: { confidence: 0.95, min_scenarios: 40 },
  metrics: [
    {
      name: "success_rate",
      baseline: 0.95,
      candidate: 0.7,
      delta: -0.25,
      low: -0.36,
      high: -0.14,
      limit: -0.1,
      is_relative: false,
      verdict: "regression",
    },
    {
      name: "cost_usd",
      baseline: null,
      candidate: 0.01,
      delta: null,
      low: null,
      high: null,
      limit: 0.15,
      is_relative: true,
      verdict: "inconclusive",
    },
  ],
};
