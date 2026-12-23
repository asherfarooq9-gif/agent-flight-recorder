import type { RunSummary } from "./types";

const UNKNOWN = "unknown";

export function formatDuration(milliseconds: number): string {
  if (milliseconds < 10) return `${milliseconds.toFixed(1)} ms`;
  if (milliseconds < 1000) return `${milliseconds.toFixed(0)} ms`;
  const seconds = Math.round(milliseconds / 1000);
  if (seconds < 60) return `${(milliseconds / 1000).toFixed(2)} s`;
  return `${Math.floor(seconds / 60)} min ${seconds % 60} s`;
}

export function formatCost(dollars: number | null): string {
  if (dollars === null) return UNKNOWN;
  return `$${dollars.toFixed(dollars >= 1 ? 2 : 4)}`;
}

/** Trials are numbered from zero in the data; people count from one. */
export function formatRunName(run: RunSummary): string {
  if (run.scenario_id === null) return `Run ${run.trace_id.slice(0, 12)}`;
  return run.trial === null ? run.scenario_id : `${run.scenario_id}, trial ${run.trial + 1}`;
}

export function formatCount(value: number): string {
  return value.toLocaleString("en-US");
}

export function formatTime(iso: string): string {
  return new Date(iso).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "medium" });
}

export function formatMetric(name: string, value: number | null): string {
  if (value === null) return UNKNOWN;
  if (name === "duration_ms") return formatDuration(value);
  if (name === "cost_usd") return formatCost(value);
  return `${(value * 100).toFixed(1)}%`;
}

/** Rates change by percentage points; cost and duration change by a percentage. */
export function formatChange(value: number | null, isRelative: boolean): string {
  if (value === null) return UNKNOWN;
  const sign = value > 0 ? "+" : "";
  return `${sign}${(value * 100).toFixed(1)}${isRelative ? "%" : " pts"}`;
}
