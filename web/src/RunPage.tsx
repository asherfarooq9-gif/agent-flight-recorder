import { useQuery } from "@tanstack/react-query";
import { getJson } from "./api";
import { formatCost, formatCount, formatDuration, formatRunName, formatTime } from "./format";
import { buildHash } from "./route";
import { STATUS_LABEL } from "./RunsPage";
import { Failure, Loading } from "./states";
import { Timeline } from "./Timeline";
import type { Finding, RunDetail, RunSummary } from "./types";

const DETECTOR_LABEL: Record<string, string> = {
  loop: "Loop",
  repeated_tool_error: "Tool keeps failing",
  budget_cost: "Over the cost budget",
  budget_tokens: "Over the token budget",
  budget_steps: "Over the step budget",
};

function Facts({ run }: { run: RunSummary }) {
  const tokens = `${formatCount(run.input_tokens)} in, ${formatCount(run.output_tokens)} out`;
  const facts: [string, string][] = [
    ["Status", STATUS_LABEL[run.status]],
    ["Score", run.score === null ? "not scored" : String(run.score)],
    ["Duration", formatDuration(run.duration_ms)],
    ["Cost", formatCost(run.cost_usd)],
    ["Tokens", tokens],
    ["Calls", `${run.model_calls} model, ${run.tool_calls} tool`],
  ];
  return (
    <dl className="facts">
      {facts.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Findings({ findings }: { findings: Finding[] }) {
  if (findings.length === 0) return null;
  return (
    <section aria-labelledby="findings">
      <h2 id="findings">Findings</h2>
      <ul className="findings">
        {findings.map((finding) => (
          <li key={`${finding.detector}${finding.message}`}>
            <strong>{DETECTOR_LABEL[finding.detector] ?? finding.detector}</strong>
            <span>{finding.message}</span>
          </li>
        ))}
      </ul>
    </section>
  );
}

export function RunPage({ traceId }: { traceId: string }) {
  const query = useQuery({
    queryKey: ["run", traceId],
    queryFn: ({ signal }) => getJson<RunDetail>(`/api/runs/${encodeURIComponent(traceId)}`, signal),
  });
  if (query.isPending) return <Loading label="Loading run" />;
  if (query.isError) return <Failure error={query.error} onRetry={() => void query.refetch()} />;
  const { run, findings, spans, is_truncated } = query.data;
  return (
    <>
      <a className="back" href={buildHash("runs")}>
        All runs
      </a>
      <h1>{formatRunName(run)}</h1>
      <p className="subtitle">
        {run.agent_name ?? "Agent not known yet"} {run.agent_version}, started{" "}
        <time dateTime={run.started_at}>{formatTime(run.started_at)}</time>
      </p>
      <Facts run={run} />
      <Findings findings={findings} />
      <section aria-labelledby="timeline">
        <h2 id="timeline">Timeline</h2>
        {is_truncated && <p>This run is very long. Only the first {spans.length} steps are shown.</p>}
        <Timeline spans={spans} flagged={new Set(findings.flatMap((item) => item.span_ids))} />
      </section>
    </>
  );
}
