import { useQuery, type UseQueryResult } from "@tanstack/react-query";
import type { AgentVersion } from "./types";

const KEY_NAME = "afr-read-key";
const TIMEOUT_MS = 15_000;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

/** Kept for this browser tab only. */
export const keyStore = {
  get: () => sessionStorage.getItem(KEY_NAME),
  set: (key: string) => {
    sessionStorage.setItem(KEY_NAME, key);
  },
  clear: () => {
    sessionStorage.removeItem(KEY_NAME);
  },
};

export async function getJson<T>(path: string, signal: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    headers: { authorization: `Bearer ${keyStore.get() ?? ""}` },
    signal: AbortSignal.any([signal, AbortSignal.timeout(TIMEOUT_MS)]),
  });
  const body: unknown = await response.json().catch(() => null);
  if (!response.ok) throw new ApiError(response.status, readProblem(body, response.status));
  return body as T;
}

function readProblem(body: unknown, status: number): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    if (typeof body.detail === "string") return body.detail;
  }
  return `The server answered with status ${status}`;
}

export function useVersions(): UseQueryResult<AgentVersion[]> {
  return useQuery({
    queryKey: ["versions"],
    queryFn: ({ signal }) => getJson<{ items: AgentVersion[] }>("/api/versions", signal),
    select: (answer) => answer.items,
  });
}
