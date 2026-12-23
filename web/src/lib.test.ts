import { describe, expect, test } from "vitest";
import { makeSpan } from "./fixtures";
import { formatCost, formatDuration, formatMetric, formatChange } from "./format";
import { buildHash, parseHash } from "./route";
import { axisTicks, buildRows } from "./waterfall";

describe("buildRows", () => {
  test("puts children under their parent and keeps time order", () => {
    const rows = buildRows([
      makeSpan({ span_id: "root" }),
      makeSpan({ span_id: "a", parent_span_id: "root", offset_ms: 10 }),
      makeSpan({ span_id: "b", parent_span_id: "root", offset_ms: 20 }),
      makeSpan({ span_id: "a1", parent_span_id: "a", offset_ms: 30 }),
    ]);
    expect(rows.map((row) => [row.span.span_id, row.depth])).toEqual([
      ["root", 0],
      ["a", 1],
      ["a1", 2],
      ["b", 1],
    ]);
  });

  test("still shows spans whose parent never arrived", () => {
    const rows = buildRows([makeSpan({ span_id: "x", parent_span_id: "lost" })]);
    expect(rows).toHaveLength(1);
    expect(rows[0]?.depth).toBe(0);
  });

  test("shows every span once even when parents form a circle", () => {
    const rows = buildRows([
      makeSpan({ span_id: "a", parent_span_id: "b" }),
      makeSpan({ span_id: "b", parent_span_id: "a" }),
      makeSpan({ span_id: "c", parent_span_id: "c" }),
    ]);
    expect(rows.map((row) => row.span.span_id).sort()).toEqual(["a", "b", "c"]);
  });
});

test("axis ticks are round numbers inside the run", () => {
  expect(axisTicks(3210)).toEqual([0, 1000, 2000, 3000]);
  expect(axisTicks(0)).toEqual([0]);
  expect(axisTicks(90)).toEqual([0, 20, 40, 60, 80]);
});

test("formats", () => {
  expect(formatDuration(0.4)).toBe("0.4 ms");
  expect(formatDuration(250)).toBe("250 ms");
  expect(formatDuration(3210)).toBe("3.21 s");
  expect(formatDuration(125000)).toBe("2 min 5 s");
  expect(formatDuration(119999)).toBe("2 min 0 s");
  expect(formatCost(null)).toBe("unknown");
  expect(formatCost(0.0042)).toBe("$0.0042");
  expect(formatCost(1.5)).toBe("$1.50");
  expect(formatMetric("success_rate", 0.95)).toBe("95.0%");
  expect(formatMetric("duration_ms", 3210)).toBe("3.21 s");
  expect(formatMetric("cost_usd", null)).toBe("unknown");
  expect(formatChange(-0.25, false)).toBe("-25.0 pts");
  expect(formatChange(0.123, true)).toBe("+12.3%");
  expect(formatChange(null, true)).toBe("unknown");
});

test("routes survive a round trip", () => {
  expect(parseHash("")).toEqual({ page: "runs", params: new URLSearchParams() });
  expect(parseHash("#/runs/abc")).toMatchObject({ page: "run", traceId: "abc" });
  expect(parseHash("#/nothing-here").page).toBe("missing");
  const route = parseHash(buildHash("compare", { agent: "a b&c", baseline: "", candidate: "2" }));
  expect(route.page).toBe("compare");
  expect([...route.params]).toEqual([
    ["agent", "a b&c"],
    ["candidate", "2"],
  ]);
});
