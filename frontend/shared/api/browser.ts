"use client";

import {
  guardDemoRequest,
  memberMutationHeaders,
  notifySessionExpired,
} from "./browser-session";
import {
  ApiTransportError,
  assertMutationIdentity,
  executeJsonApiRequest,
  normalizeApiPath,
  type ApiJsonResponse,
  type ApiMutationIdentity,
  type PublicApiErrorContract,
} from "./core";

export const BROWSER_API_TIMEOUT_MS = 15_000;

interface BrowserRequestBase {
  body?: BodyInit | null;
  errorContract: PublicApiErrorContract;
  headers?: HeadersInit;
  responseBody?: "json" | "empty";
  sessionExpiry?: "local" | "notify";
  signal?: AbortSignal;
  timeoutMs?: number;
}

interface BrowserQueryRequest extends BrowserRequestBase {
  kind: "query";
  method?: "GET" | "HEAD";
  retry?: "never" | "transient";
}

interface BrowserMutationRequest extends BrowserRequestBase {
  csrf: "member";
  identity: ApiMutationIdentity | null;
  kind: "mutation";
  method: "DELETE" | "PATCH" | "POST" | "PUT";
}

export type BrowserApiRequestOptions =
  | BrowserQueryRequest
  | BrowserMutationRequest;

// A public read sends no credentials, so a failure must not trigger sign-in recovery.
export function anonymousBrowserQuery(
  path: string,
  options: { errorContract: PublicApiErrorContract; signal: AbortSignal },
): Promise<ApiJsonResponse> {
  return executeJsonApiRequest(
    normalizeApiPath(path),
    {
      cache: "no-store",
      credentials: "omit",
      headers: { Accept: "application/json" },
      method: "GET",
      redirect: "error",
    },
    {
      errorContract: options.errorContract,
      kind: "query",
      retry: "never",
      signal: options.signal,
      timeoutMs: BROWSER_API_TIMEOUT_MS,
    },
  );
}

export async function browserApiRequest(
  path: string,
  options: BrowserApiRequestOptions,
): Promise<ApiJsonResponse> {
  const target = normalizeApiPath(path);
  const headers = new Headers(options.headers);
  if (!headers.has("Accept")) headers.set("Accept", "application/json");

  const verifyVisit = guardDemoRequest(options.kind);
  if (options.kind === "mutation") {
    // Only operations whose backend contract is idempotent carry an identity.
    // Strip a caller-supplied header so identity can never bypass validation.
    headers.delete("Idempotency-Key");
    if (options.identity !== null) {
      const identity = assertMutationIdentity(options.identity);
      headers.set("Idempotency-Key", identity.idempotencyKey);
    }
    for (const [name, value] of Object.entries(memberMutationHeaders())) {
      headers.set(name, value);
    }
  }

  let response: ApiJsonResponse;
  try {
    response = await executeJsonApiRequest(
      target,
      {
        body: options.body,
        cache: "no-store",
        credentials: "same-origin",
        headers,
        method: options.method ?? "GET",
        redirect: "error",
      },
      {
        errorContract: verifyVisit ? {
          ...options.errorContract,
          knownCodes: new Set([...options.errorContract.knownCodes, "sandbox_unavailable"]),
        } : options.errorContract,
        kind: options.kind,
        responseBody: options.responseBody,
        // Retrying with cookies from a replacement visit could read its data.
        retry: options.kind === "query" && !verifyVisit ? options.retry : "never",
        signal: options.signal,
        timeoutMs: options.timeoutMs ?? BROWSER_API_TIMEOUT_MS,
      },
    );
  } catch (error) {
    verifyVisit?.();
    if (
      error instanceof ApiTransportError &&
      ((error.status === 401 && options.sessionExpiry !== "local") ||
        (verifyVisit && error.code === "sandbox_unavailable"))
    ) {
      notifySessionExpired();
    }
    throw error;
  }
  verifyVisit?.();
  return response;
}
