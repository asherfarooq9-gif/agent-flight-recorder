import type { SpanView } from "./types";

export interface Row {
  span: SpanView;
  depth: number;
}

/** Order spans as a tree. Every span appears exactly once, even with lost or circular parents. */
export function buildRows(spans: SpanView[]): Row[] {
  const ids = new Set(spans.map((span) => span.span_id));
  const isTop = (span: SpanView) =>
    span.parent_span_id === null || !ids.has(span.parent_span_id);
  const children = Map.groupBy(
    spans.filter((span) => !isTop(span)),
    (span) => span.parent_span_id,
  );
  const seen = new Set<string>();
  const rows: Row[] = [];
  const visit = (start: SpanView) => {
    const stack: Row[] = [{ span: start, depth: 0 }];
    for (let row = stack.pop(); row; row = stack.pop()) {
      if (seen.has(row.span.span_id)) continue;
      seen.add(row.span.span_id);
      rows.push(row);
      const depth = row.depth + 1;
      const next = children.get(row.span.span_id) ?? [];
      stack.push(...next.toReversed().map((span) => ({ span, depth })));
    }
  };
  spans.filter(isTop).forEach(visit);
  spans.forEach(visit); // what is left can only be reached through a circle
  return rows;
}

export function axisTicks(totalMs: number): number[] {
  if (totalMs <= 0) return [0];
  const power = 10 ** Math.floor(Math.log10(totalMs));
  const step = [0.2, 0.5, 1, 2].map((f) => f * power).find((s) => totalMs / s <= 5) ?? power * 2;
  return Array.from({ length: Math.floor(totalMs / step) + 1 }, (_, index) => index * step);
}
