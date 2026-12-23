import { useInfiniteQuery } from "@tanstack/react-query";
import { getJson, useVersions } from "./api";
import { formatCost, formatCount, formatDuration, formatRunName, formatTime } from "./format";
import { buildHash, navigate } from "./route";
import { Empty, Failure, Loading } from "./states";
import type { RunPage, RunSummary } from "./types";

const FILTERS = ["agent", "version", "status", "flagged"] as const;
type Filters = Record<(typeof FILTERS)[number], string>;

function readFilters(params: URLSearchParams): Filters {
  const read = (name: string) => params.get(name) ?? "";
  return {
    agent: read("agent"),
    version: read("version"),
    status: read("status"),
    flagged: read("flagged"),
  };
}

function FilterBar({ filters }: { filters: Filters }) {
  const versions = useVersions();
  const apply = (changes: Partial<Filters>) => {
    navigate(buildHash("runs", { ...filters, ...changes }));
  };
  const items = versions.data ?? [];
  const selected = items.findIndex(
    (item) => item.agent_name === filters.agent && item.agent_version === filters.version,
  );
  return (
    <form className="filters" aria-label="Filter runs">
      <div className="field">
        <label htmlFor="version">Version</label>
        <select
          id="version"
          value={selected}
          onChange={(event) => {
            const item = items[Number(event.target.value)];
            apply({ agent: item?.agent_name ?? "", version: item?.agent_version ?? "" });
          }}
        >
          <option value={-1}>All versions</option>
          {items.map((item, index) => (
            <option key={`${item.agent_name} ${item.agent_version}`} value={index}>
              {item.agent_name} {item.agent_version}
            </option>
          ))}
        </select>
      </div>
      <div className="field">
        <label htmlFor="status">Status</label>
        <select
          id="status"
          value={filters.status}
          onChange={(event) => {
            apply({ status: event.target.value });
          }}
        >
          <option value="">Any status</option>
          <option value="ok">Finished</option>
          <option value="error">Failed</option>
          <option value="incomplete">Incomplete</option>
        </select>
      </div>
      <label className="check">
        <input
          type="checkbox"
          checked={filters.flagged === "true"}
          onChange={(event) => {
            apply({ flagged: event.target.checked ? "true" : "" });
          }}
        />
        Only runs with findings
      </label>
    </form>
  );
}

export const STATUS_LABEL = { ok: "finished", error: "failed", incomplete: "incomplete" };

function RunRow({ run }: { run: RunSummary }) {
  return (
    <tr>
      <th scope="row" data-label="Run">
        <a href={buildHash(`runs/${run.trace_id}`)}>{formatRunName(run)}</a>
      </th>
      <td data-label="Agent">
        <span>
          {run.agent_name ?? "not known yet"} {run.agent_version}
        </span>
      </td>
      <td data-label="Status" className={`status-${run.status}`}>
        {STATUS_LABEL[run.status]}
      </td>
      <td data-label="Findings" className="num">
        {run.finding_count > 0 ? <strong className="flag">{run.finding_count}</strong> : "0"}
      </td>
      <td data-label="Duration" className="num">
        {formatDuration(run.duration_ms)}
      </td>
      <td data-label="Tokens" className="num">
        {formatCount(run.input_tokens + run.output_tokens)}
      </td>
      <td data-label="Cost" className="num">
        {formatCost(run.cost_usd)}
      </td>
      <td data-label="Started">
        <time dateTime={run.started_at}>{formatTime(run.started_at)}</time>
      </td>
    </tr>
  );
}

function RunTable({ runs }: { runs: RunSummary[] }) {
  return (
    <table className="stack">
      <caption className="visually-hidden">Recorded runs, newest first</caption>
      <thead>
        <tr>
          <th scope="col">Run</th>
          <th scope="col">Agent</th>
          <th scope="col">Status</th>
          <th scope="col" className="num">
            Findings
          </th>
          <th scope="col" className="num">
            Duration
          </th>
          <th scope="col" className="num">
            Tokens
          </th>
          <th scope="col" className="num">
            Cost
          </th>
          <th scope="col">Started</th>
        </tr>
      </thead>
      <tbody>
        {runs.map((run) => (
          <RunRow key={run.trace_id} run={run} />
        ))}
      </tbody>
    </table>
  );
}

function NoRuns({ isFiltered }: { isFiltered: boolean }) {
  return isFiltered ? (
    <Empty title="No runs match these filters">
      <a href={buildHash("runs")}>Clear filters</a>
    </Empty>
  ) : (
    <Empty title="No runs recorded yet">
      <p>Record some with the offline demo agent:</p>
      <pre>afr demo-suite --agent-version 1.0.0</pre>
    </Empty>
  );
}

export function RunsPage({ params }: { params: URLSearchParams }) {
  const filters = readFilters(params);
  const query = useInfiniteQuery({
    queryKey: ["runs", filters],
    queryFn: ({ pageParam, signal }) => {
      const filled = Object.entries({ ...filters, cursor: pageParam }).filter(([, v]) => v !== "");
      return getJson<RunPage>(`/api/runs?${new URLSearchParams(filled).toString()}`, signal);
    },
    initialPageParam: "",
    getNextPageParam: (page) => page.next_cursor,
  });
  const runs = query.data?.pages.flatMap((page) => page.items) ?? [];
  return (
    <>
      <h1>Runs</h1>
      <FilterBar filters={filters} />
      {query.isPending && <Loading label="Loading runs" />}
      {query.isError && <Failure error={query.error} onRetry={() => void query.refetch()} />}
      {query.isSuccess && runs.length === 0 && (
        <NoRuns isFiltered={FILTERS.some((name) => filters[name] !== "")} />
      )}
      {runs.length > 0 && <RunTable runs={runs} />}
      {query.hasNextPage && (
        <button
          type="button"
          className="button more"
          disabled={query.isFetchingNextPage}
          onClick={() => void query.fetchNextPage()}
        >
          {query.isFetchingNextPage ? "Loading" : "Load older runs"}
        </button>
      )}
    </>
  );
}
