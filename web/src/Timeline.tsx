import { useState, type CSSProperties } from "react";
import { formatCost, formatCount, formatDuration } from "./format";
import type { SpanView } from "./types";
import { axisTicks, buildRows, type Row } from "./waterfall";

type Kind = "agent" | "model" | "tool" | "other";

function kindOf(span: SpanView): Kind {
  if (span.operation === "invoke_agent") return "agent";
  if (span.operation === "execute_tool") return "tool";
  return span.model ? "model" : "other";
}

function labelOf(span: SpanView): string {
  return span.tool_name ?? span.model?.split("/").at(-1) ?? span.name;
}

/** CSS custom properties are not part of React's style type. */
function cssVars(values: Record<`--${string}`, string | number>): CSSProperties {
  return values;
}

function Details({ span }: { span: SpanView }) {
  const error = [span.error_type, span.status_message].filter(Boolean).join(": ");
  const tokens =
    span.input_tokens === null
      ? null
      : `${formatCount(span.input_tokens)} in (${formatCount(span.cached_tokens ?? 0)} cached), ` +
        `${formatCount(span.output_tokens ?? 0)} out`;
  const facts: [string, string | null][] = [
    ["Error", span.is_error ? error || "failed without a message" : null],
    ["Tokens", tokens],
    ["Cost", span.model ? formatCost(span.cost_usd) : null],
    ["Price table", span.price_version],
  ];
  return (
    <div className="step-details">
      <dl>
        {facts
          .filter(([, value]) => value !== null)
          .map(([name, value]) => (
            <div key={name}>
              <dt>{name}</dt>
              <dd>{value}</dd>
            </div>
          ))}
      </dl>
      <pre tabIndex={0} aria-label="Recorded attributes">
        {JSON.stringify(span.attributes, null, 2)}
      </pre>
    </div>
  );
}

interface StepProps {
  row: Row;
  totalMs: number;
  isFlagged: boolean;
  isOpen: boolean;
  onToggle: () => void;
}

function Step({ row: { span, depth }, totalMs, isFlagged, isOpen, onToggle }: StepProps) {
  const kind = kindOf(span);
  const position = cssVars({
    "--start": span.offset_ms / totalMs,
    "--share": span.duration_ms / totalMs,
  });
  return (
    <li>
      <button type="button" className="step" aria-expanded={isOpen} onClick={onToggle}>
        <span className="step-name" style={cssVars({ "--depth": Math.min(depth, 8) })}>
          <span>{labelOf(span)}</span>
          <span className="step-kind">
            {kind}
            {span.is_error && <span className="failed"> failed</span>}
            {isFlagged && <span className="flag"> finding</span>}
          </span>
        </span>
        <span className="track" aria-hidden="true">
          <span className={`bar ${span.is_error ? "bar-error" : `bar-${kind}`}`} style={position} />
        </span>
        <span className="num step-time">{formatDuration(span.duration_ms)}</span>
      </button>
      {isOpen && <Details span={span} />}
    </li>
  );
}

export function Timeline({ spans, flagged }: { spans: SpanView[]; flagged: Set<string> }) {
  const [openId, setOpenId] = useState<string | null>(null);
  const totalMs = Math.max(1, ...spans.map((span) => span.offset_ms + span.duration_ms));
  return (
    <div className="timeline">
      <div className="legend">
        <span className="key bar-model">Model call</span>
        <span className="key bar-tool">Tool call</span>
        <span className="key bar-error">Failed</span>
      </div>
      <div className="axis" aria-hidden="true">
        <div className="axis-track">
          {axisTicks(totalMs).map((tick) => (
            <span key={tick} style={cssVars({ "--start": tick / totalMs })}>
              {tick === 0 ? "0" : formatDuration(tick)}
            </span>
          ))}
        </div>
      </div>
      <ol aria-label="Steps in time order">
        {buildRows(spans).map((row) => (
          <Step
            key={row.span.span_id}
            row={row}
            totalMs={totalMs}
            isFlagged={flagged.has(row.span.span_id)}
            isOpen={openId === row.span.span_id}
            onToggle={() => {
              setOpenId((id) => (id === row.span.span_id ? null : row.span.span_id));
            }}
          />
        ))}
      </ol>
    </div>
  );
}
