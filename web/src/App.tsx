import { QueryCache, QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import { ApiError, keyStore } from "./api";
import { ComparePage } from "./ComparePage";
import { KeyForm } from "./KeyForm";
import { buildHash, parseHash, useHash, type Route } from "./route";
import { RunPage } from "./RunPage";
import { RunsPage } from "./RunsPage";

function createClient(onRejected: () => void): QueryClient {
  return new QueryClient({
    queryCache: new QueryCache({
      onError: (error) => {
        if (error instanceof ApiError && error.status === 401) onRejected();
      },
    }),
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        // A 4xx answer will not change by asking again.
        retry: (count, error) => count < 2 && !(error instanceof ApiError && error.status < 500),
      },
    },
  });
}

function Page({ route }: { route: Route }) {
  if (route.page === "run" && route.traceId) {
    return <RunPage key={route.traceId} traceId={route.traceId} />;
  }
  if (route.page === "runs") return <RunsPage params={route.params} />;
  if (route.page === "compare") return <ComparePage params={route.params} />;
  return (
    <div className="notice">
      <h1>This page does not exist</h1>
      <a href={buildHash("runs")}>Go to runs</a>
    </div>
  );
}

export function App() {
  const [hasKey, setHasKey] = useState(() => keyStore.get() !== null);
  const [problem, setProblem] = useState<string | null>(null);
  const route = parseHash(useHash());

  const signOut = (reason: string | null) => {
    keyStore.clear();
    setProblem(reason);
    setHasKey(false);
  };
  const [client] = useState(() =>
    createClient(() => {
      signOut("The server did not accept that key. Check AFR_READ_KEY.");
    }),
  );

  if (!hasKey) {
    return (
      <KeyForm
        problem={problem}
        onKey={(key) => {
          keyStore.set(key);
          client.clear();
          setProblem(null);
          setHasKey(true);
        }}
      />
    );
  }

  const isRuns = route.page === "runs" || route.page === "run";
  return (
    <QueryClientProvider client={client}>
      <header className="topbar">
        <div className="container topbar-row">
          <a className="wordmark" href={buildHash("runs")}>
            Flight recorder
          </a>
          <nav aria-label="Main">
            <a href={buildHash("runs")} aria-current={isRuns ? "page" : undefined}>
              Runs
            </a>
            <a href={buildHash("compare")} aria-current={route.page === "compare" ? "page" : undefined}>
              Compare
            </a>
          </nav>
          <button
            type="button"
            className="button quiet"
            onClick={() => {
              signOut(null);
            }}
          >
            Forget key
          </button>
        </div>
      </header>
      <main className="container page">
        <Page route={route} />
      </main>
    </QueryClientProvider>
  );
}
