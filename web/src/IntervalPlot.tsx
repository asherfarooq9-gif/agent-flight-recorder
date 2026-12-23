import type { MetricResult } from "./types";

const WIDTH = 220;
const HEIGHT = 36;
const MIDDLE = 14;
const PADDING = 6;

/** Likely range of the change, with "no change" and the allowed limit marked. Each row has its own
 * scale, because the table beside it already gives the numbers. */
export function IntervalPlot({ metric }: { metric: MetricResult }) {
  const { low, high, delta, limit, verdict } = metric;
  if (low === null || high === null || delta === null) return <span>no range</span>;
  const reach = Math.max(Math.abs(low), Math.abs(high), Math.abs(limit)) * 1.1;
  const x = (value: number) => PADDING + ((value / reach + 1) / 2) * (WIDTH - 2 * PADDING);
  const edge = limit < 0 ? 0 : WIDTH;
  return (
    <svg
      className={`interval verdict-${verdict}`}
      viewBox={`0 0 ${WIDTH} ${HEIGHT}`}
      width={WIDTH}
      height={HEIGHT}
      aria-hidden="true"
    >
      <rect
        className="unsafe"
        x={Math.min(edge, x(limit))}
        y={0}
        width={Math.abs(edge - x(limit))}
        height={MIDDLE * 2}
      />
      <line className="zero" x1={x(0)} x2={x(0)} y1={0} y2={MIDDLE * 2} />
      <line className="limit" x1={x(limit)} x2={x(limit)} y1={0} y2={MIDDLE * 2} />
      <line className="range" x1={x(low)} x2={x(high)} y1={MIDDLE} y2={MIDDLE} />
      <circle className="point" cx={x(delta)} cy={MIDDLE} r={5} />
      <text x={x(limit)} y={HEIGHT} textAnchor={limit < 0 ? "end" : "start"}>
        limit
      </text>
      <text x={x(0)} y={HEIGHT} textAnchor="middle">
        0
      </text>
    </svg>
  );
}
