import { ApiTransportError } from "./core";

export const AUTH_SESSION_EXPIRED_EVENT = "recipe-lab:auth-session-expired";
export const CSRF_COOKIE_NAME = "recipe_lab_csrf";

export function notifySessionExpired() {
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
let boundSession: { csrf: string | null } | undefined;

export function bindBrowserSession() {
  const binding = { csrf: readCookie(CSRF_COOKIE_NAME) };
  boundSession = binding;
  return () => {
    if (boundSession === binding) boundSession = undefined;
  };
}

export function assertSessionUnchanged(expected: string | null, received = false) {
  if (readCookie(CSRF_COOKIE_NAME) !== expected) {
    notifySessionExpired();
    throw new ApiTransportError({
      authenticationRecovery: "sign_in",
      code: "authentication_required",
      outcome: received ? null : "rejected",
      reason: received ? "invalid_response" : "not_sent",
      status: 401,
    });
  }
}

export function checkBoundSession(received = false) {
  if (boundSession) assertSessionUnchanged(boundSession.csrf, received);
}

export function memberMutationHeaders(): Record<string, string> {
  checkBoundSession();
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
