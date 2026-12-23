import { useQuery } from "@tanstack/react-query";
import { getJson, useVersions } from "./api";
import { formatChange, formatMetric } from "./format";
import { IntervalPlot } from "./IntervalPlot";
import { buildHash, navigate } from "./route";
import { Empty, Failure, Loading } from "./states";
import type { AgentVersion, GateReport, MetricResult, Verdict } from "./types";

const METRIC_LABEL: Record<string, string> = {
  success_rate: "Success rate",
  flagged_rate: "Runs with findings",
  cost_usd: "Cost per run",
  duration_ms: "Duration per run",
};
const METRIC_VERDICT: Record<Verdict, string> = {
  pass: "within limit",
  regression: "worse",
  inconclusive: "not proven",
};

interface Choice {
  agent: string;
  baseline: string;
  candidate: string;
}

function headline(verdict: Verdict, candidate: string): string {
  if (verdict === "pass") return `Passed: ${candidate} stays within the limits`;
  if (verdict === "regression") return `Blocked: ${candidate} is worse`;
  return `Blocked: not enough proof about ${candidate}`;
}

function VersionPicker({ choice, versions }: { choice: Choice; versions: AgentVersion[] }) {
  const scored = versions.filter((item) => item.scored_runs > 0);
  const agents = [...new Set(scored.map((item) => item.agent_name))];
  const agent = choice.agent || (agents[0] ?? "");
  const options = scored.filter((item) => item.agent_name === agent);
  const pick = (name: keyof Choice, label: string, values: string[], value: string) => (
    <div className="field">
      <label htmlFor={name}>{label}</label>
      <select
        id={name}
        value={value}
        onChange={(event) => {
          const reset = name === "agent" ? { baseline: "", candidate: "" } : {};
          navigate(
            buildHash("compare", { ...choice, agent, ...reset, [name]: event.target.value }),
          );
        }}
      >
        <option value="">Choose</option>
        {values.map((item) => (
          <option key={item}>{item}</option>
        ))}
      </select>
    </div>
  );
  const names = options.map((item) => item.agent_version);
  return (
    <form className="filters" aria-label="Versions to compare">
      {pick("agent", "Agent", agents, agent)}
      {pick("baseline", "Released version", names, choice.baseline)}
      {pick("candidate", "New version", names, choice.candidate)}
    </form>
  );
}

function MetricRow({ metric }: { metric: MetricResult }) {
  const change = (value: number | null) => formatChange(value, metric.is_relative);
  return (
    <tr>
      <th scope="row" data-label="Measure">
        {METRIC_LABEL[metric.name] ?? metric.name}
      </th>
      <td data-label="Released" className="num">
        {formatMetric(metric.name, metric.baseline)}
      </td>
      <td data-label="New" className="num">
        {formatMetric(metric.name, metric.candidate)}
      </td>
      <td data-label="Change" className="num">
        {change(metric.delta)}
      </td>
      <td data-label="Likely range" className="num">
        {metric.low === null ? "unknown" : `${change(metric.low)} to ${change(metric.high)}`}
      </td>
      <td data-label="Range against limit">
        <IntervalPlot metric={metric} />
      </td>
      <td data-label="Verdict" className={`verdict-${metric.verdict}`}>
        {METRIC_VERDICT[metric.verdict]}
      </td>
    </tr>
  );
}

function Report({ report, candidate }: { report: GateReport; candidate: string }) {
  return (
    <section aria-labelledby="verdict">
      <h2 id="verdict" className={`verdict verdict-${report.verdict}`}>
        {headline(report.verdict, candidate)}
      </h2>
      <p>
        Based on {report.scenarios} scenarios that both versions ran. A measure passes only when its
        whole likely range stays on the safe side of the limit. Cost and duration changes are typical
        changes per scenario, so a few expensive scenarios do not decide them.
      </p>
      {report.problems.map((problem) => (
        <p key={problem} className="problem">
          {problem}
        </p>
      ))}
      <table className="stack">
        <caption className="visually-hidden">Change of each measure between the versions</caption>
        <thead>
          <tr>
            <th scope="col">Measure</th>
            <th scope="col" className="num">
              Released
            </th>
            <th scope="col" className="num">
              New
            </th>
            <th scope="col" className="num">
              Change
            </th>
            <th scope="col" className="num">
              Likely range
            </th>
            <th scope="col">Range against limit</th>
            <th scope="col">Verdict</th>
          </tr>
        </thead>
        <tbody>
          {report.metrics.map((metric) => (
            <MetricRow key={metric.name} metric={metric} />
          ))}
        </tbody>
      </table>
    </section>
  );
}

function Comparison({ choice }: { choice: Choice }) {
  const query = useQuery({
    queryKey: ["compare", choice],
    queryFn: ({ signal }) =>
      getJson<GateReport>(`/api/compare?${new URLSearchParams({ ...choice }).toString()}`, signal),
  });
  if (query.isPending) return <Loading label="Comparing versions" />;
  if (query.isError) return <Failure error={query.error} onRetry={() => void query.refetch()} />;
  return <Report report={query.data} candidate={choice.candidate} />;
}

export function ComparePage({ params }: { params: URLSearchParams }) {
  const versions = useVersions();
  const choice: Choice = {
    agent: params.get("agent") ?? "",
    baseline: params.get("baseline") ?? "",
    candidate: params.get("candidate") ?? "",
  };
  const isReady = choice.agent !== "" && choice.baseline !== "" && choice.candidate !== "";
  return (
    <>
      <h1>Compare versions</h1>
      {versions.isPending && <Loading label="Loading versions" />}
      {versions.isError && (
        <Failure error={versions.error} onRetry={() => void versions.refetch()} />
      )}
      {versions.isSuccess && <VersionPicker choice={choice} versions={versions.data} />}
      {versions.isSuccess && !isReady && (
        <Empty title="Choose two versions to compare">
          <p>Only versions with scored scenario runs are listed.</p>
        </Empty>
      )}
      {versions.isSuccess && isReady && <Comparison choice={choice} />}
    </>
  );
}
