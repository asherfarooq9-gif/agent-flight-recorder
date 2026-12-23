import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, test, vi } from "vitest";
import { App } from "./App";
import { detail, makeRun, report, versions } from "./fixtures";

type Handler = (url: URL, init: RequestInit | undefined) => { status?: number; body: unknown };

function stubApi(handler: Handler) {
  const calls: URL[] = [];
  vi.stubGlobal("fetch", (input: string, init?: RequestInit) => {
    const url = new URL(input, "http://localhost");
    calls.push(url);
    const { status = 200, body } = handler(url, init);
    return Promise.resolve(new Response(JSON.stringify(body), { status }));
  });
  return calls;
}

const normal: Handler = (url) => {
  if (url.pathname === "/api/versions") return { body: versions };
  if (url.pathname === "/api/compare") return { body: report };
  if (url.pathname === "/api/runs") return { body: { items: [makeRun()], next_cursor: null } };
  return { body: detail };
};

function open(hash: string) {
  window.location.hash = hash;
  render(<App />);
}

describe("signing in", () => {
  test("asks for the read key, uses it, and can forget it", async () => {
    let sent: string | null = null;
    stubApi((url, init) => {
      sent = new Headers(init?.headers).get("authorization");
      return normal(url, init);
    });
    open("");
    await userEvent.type(screen.getByLabelText("Read key"), "my-key");
    await userEvent.click(screen.getByRole("button", { name: "Open dashboard" }));
    expect(await screen.findByRole("link", { name: /cancel_open-03/ })).toBeInTheDocument();
    expect(sent).toBe("Bearer my-key");
    await userEvent.click(screen.getByRole("button", { name: "Forget key" }));
    expect(screen.getByLabelText("Read key")).toBeInTheDocument();
    expect(sessionStorage).toHaveLength(0);
  });

  test("a rejected key returns to the form with the reason", async () => {
    sessionStorage.setItem("afr-read-key", "old");
    stubApi(() => ({ status: 401, body: { detail: "no" } }));
    open("");
    expect(await screen.findByRole("alert")).toHaveTextContent("The server did not accept that key");
    expect(screen.getByLabelText("Read key")).toBeInTheDocument();
  });
});

describe("with a key", () => {
  beforeEach(() => {
    sessionStorage.setItem("afr-read-key", "key");
  });

  test("the run list shows loading, then rows that link to the run", async () => {
    stubApi(normal);
    open("");
    expect(screen.getByText("Loading runs")).toBeInTheDocument();
    const link = await screen.findByRole("link", { name: /cancel_open-03/ });
    expect(link).toHaveAttribute("href", `#/runs/${"a".repeat(32)}`);
    expect(link).toHaveTextContent("trial 1");
    expect(screen.getByText("$0.0042")).toBeInTheDocument();
  });

  test("an empty recorder explains how to record a run", async () => {
    stubApi((url) => ({ body: { items: [], next_cursor: null, path: url.pathname } }));
    open("");
    expect(await screen.findByText("No runs recorded yet")).toBeInTheDocument();
  });

  test("empty filters offer to clear them", async () => {
    stubApi((url) =>
      url.searchParams.has("status") ? { body: { items: [], next_cursor: null } } : normal(url, {}),
    );
    open("#/runs?status=error");
    await userEvent.click(await screen.findByRole("link", { name: "Clear filters" }));
    expect(await screen.findByRole("link", { name: /cancel_open-03/ })).toBeInTheDocument();
  });

  test("a server error is shown and can be retried", async () => {
    let isBroken = true;
    stubApi((url, init) =>
      isBroken ? { status: 422, body: { detail: "cursor is not valid" } } : normal(url, init),
    );
    open("");
    expect(await screen.findByRole("alert")).toHaveTextContent("cursor is not valid");
    isBroken = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("link", { name: /cancel_open-03/ })).toBeInTheDocument();
  });

  test("filters go into the address and the request", async () => {
    const calls = stubApi(normal);
    open("");
    await screen.findByRole("link", { name: /cancel_open-03/ });
    await userEvent.click(screen.getByLabelText("Only runs with findings"));
    await waitFor(() => {
      expect(window.location.hash).toBe("#/runs?flagged=true");
    });
    await userEvent.selectOptions(await screen.findByLabelText("Version"), "support-desk 1.0.0");
    await waitFor(() => {
      const last = calls.at(-1)?.searchParams;
      expect(last?.get("version")).toBe("1.0.0");
      expect(last?.get("flagged")).toBe("true");
    });
  });

  test("a filter control never flips back while the address changes", async () => {
    stubApi(normal);
    open("");
    const box = await screen.findByLabelText("Only runs with findings");
    fireEvent.click(box);
    expect(box).toBeChecked();
  });

  test("older runs are added below", async () => {
    stubApi((url, init) => {
      if (url.pathname !== "/api/runs") return normal(url, init);
      return url.searchParams.get("cursor") === "next"
        ? { body: { items: [makeRun({ trace_id: "b", scenario_id: "older" })], next_cursor: null } }
        : { body: { items: [makeRun()], next_cursor: "next" } };
    });
    open("");
    await userEvent.click(await screen.findByRole("button", { name: "Load older runs" }));
    expect(await screen.findByRole("link", { name: /older/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /cancel_open-03/ })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Load older runs" })).not.toBeInTheDocument();
  });

  test("a run shows its findings and opens span details", async () => {
    stubApi(normal);
    open("#/runs/abc");
    expect(await screen.findByText("lookup_order repeated 3 times")).toBeInTheDocument();
    const timeline = screen.getByRole("list", { name: "Steps in time order" });
    expect(within(timeline).getAllByRole("listitem")).toHaveLength(3);
    const step = within(timeline).getByRole("button", { name: /lookup_order.*failed/ });
    expect(step).toHaveAttribute("aria-expanded", "false");
    await userEvent.click(step);
    expect(step).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByText("TimeoutError: lookup_order did not answer")).toBeInTheDocument();
    expect(screen.getByText(/A-1003/)).toBeInTheDocument();
  });

  test("a missing run says so", async () => {
    stubApi(() => ({ status: 404, body: { detail: "run not found" } }));
    open("#/runs/abc");
    expect(await screen.findByRole("alert")).toHaveTextContent("run not found");
  });

  test("compare asks for two versions first", async () => {
    stubApi(normal);
    open("#/compare");
    expect(await screen.findByText("Choose two versions to compare")).toBeInTheDocument();
  });

  test("compare explains the verdict with numbers in a table", async () => {
    stubApi(normal);
    open("#/compare?agent=support-desk&baseline=1.0.0&candidate=2.0.0");
    expect(await screen.findByRole("heading", { name: "Blocked: 2.0.0 is worse than the limits allow" })).toBeVisible();
    const row = screen.getByRole("row", { name: /Success rate/ });
    expect(row).toHaveTextContent("-25.0 pts");
    expect(row).toHaveTextContent("beyond limit");
    expect(row).toHaveTextContent("-10.0 pts");
    expect(screen.getByRole("columnheader", { name: "90% range" })).toBeVisible();
    expect(screen.getByText(/default limits/)).toBeVisible();
    expect(screen.getByText(/share one scale/)).toBeVisible();
    expect(screen.getByRole("row", { name: /Cost per run/ })).toHaveTextContent("undecided");
  });

  test("a version is not compared with itself", async () => {
    const calls = stubApi(normal);
    open("#/compare?agent=support-desk&baseline=1.0.0&candidate=1.0.0");
    expect(await screen.findByText("Choose two different versions")).toBeInTheDocument();
    expect(calls.map((url) => url.pathname)).not.toContain("/api/compare");
  });

  test("an unknown address has a way back", () => {
    stubApi(normal);
    open("#/other");
    expect(screen.getByRole("link", { name: "Go to runs" })).toBeInTheDocument();
  });
});
