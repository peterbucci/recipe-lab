import { ApiTransportError, type ApiRequestKind } from "./core";

export const AUTH_SESSION_EXPIRED_EVENT = "recipe-lab:auth-session-expired";
export const CSRF_COOKIE_NAME = "recipe_lab_csrf";

export function notifySessionExpired() {
  if (boundSession) boundSession.ended = true;
  if (typeof window !== "undefined") {
    window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT));
  }
}

export function readCookie(name: string, cookieHeader?: string): string | null {
  const cookies =
    cookieHeader ?? (typeof document === "undefined" ? "" : document.cookie);

  for (const entry of cookies.split(";")) {
    const [rawName, ...rawValueParts] = entry.trim().split("=");
    if (rawName !== name) continue;
    const rawValue = rawValueParts.join("=");
    try {
      return decodeURIComponent(rawValue);
    } catch {
      return rawValue;
    }
  }
  return null;
}

// Cookies are shared by tabs. Keep the mounted session's original CSRF
// evidence in memory so an old page cannot borrow a replacement session.
let boundSession: { csrf: string | null; deadline: number; ended: boolean } | undefined;

export function bindBrowserSession(expiresAt?: string | null) {
  const binding = {
    csrf: readCookie(CSRF_COOKIE_NAME),
    deadline: expiresAt ? Date.parse(expiresAt) : Infinity,
    ended: false,
  };
  boundSession = binding;
  return () => {
    if (boundSession === binding) boundSession = undefined;
  };
}

export function assertSessionUnchanged(expected: string | null, received = false, mutation = false) {
  if (readCookie(CSRF_COOKIE_NAME) !== expected ||
      boundSession?.ended || (boundSession && Date.now() >= boundSession.deadline)) {
    notifySessionExpired();
    throw new ApiTransportError({
      authenticationRecovery: "sign_in",
      code: "authentication_required",
      outcome: received ? (mutation ? "unknown" : null) : "rejected",
      reason: received ? "invalid_response" : "not_sent",
      status: 401,
    });
  }
}

// Compare with the binding that dispatched this request, even if the new
// visitor has already mounted and their current cookie is valid.
export function guardDemoRequest(kind: ApiRequestKind) {
  const binding = boundSession;
  if (!binding) return;
  assertSessionUnchanged(binding.csrf);
  return () => {
    if (binding !== boundSession) {
      throw new ApiTransportError({
        code: "request_aborted",
        outcome: kind === "mutation" ? "unknown" : null,
        reason: "aborted",
        status: 0,
      });
    }
    assertSessionUnchanged(binding.csrf, true, kind === "mutation");
  };
}

export function memberMutationHeaders(): Record<string, string> {
  if (boundSession) assertSessionUnchanged(boundSession.csrf);
  const csrfToken = boundSession ? boundSession.csrf : readCookie(CSRF_COOKIE_NAME);
  if (!csrfToken) {
    notifySessionExpired();
    throw new ApiTransportError({
      authenticationRecovery: "sign_in",
      code: "csrf_token_unavailable",
      outcome: "rejected",
      reason: "not_sent",
      status: 401,
    });
  }
  return { "X-CSRF-Token": csrfToken };
}
