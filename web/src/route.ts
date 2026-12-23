import { useSyncExternalStore } from "react";

export interface Route {
  page: "runs" | "run" | "compare" | "missing";
  traceId?: string;
  params: URLSearchParams;
}

/** State lives in the address, so a filtered list or a comparison can be shared as a link. */
export function parseHash(hash: string): Route {
  const [path = "", query = ""] = hash.replace(/^#\/?/, "").split("?");
  const params = new URLSearchParams(query);
  const [page, traceId] = path.split("/");
  if (page === "" || (page === "runs" && !traceId)) return { page: "runs", params };
  if (page === "runs" && traceId) return { page: "run", traceId, params };
  if (page === "compare") return { page: "compare", params };
  return { page: "missing", params };
}

export function buildHash(page: string, values: Record<string, string> = {}): string {
  const filled = Object.entries(values).filter(([, value]) => value !== "");
  const query = new URLSearchParams(filled).toString();
  return `#/${page}${query ? `?${query}` : ""}`;
}

export function navigate(hash: string): void {
  window.location.hash = hash;
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener("hashchange", onChange);
  return () => {
    window.removeEventListener("hashchange", onChange);
  };
}

export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}
