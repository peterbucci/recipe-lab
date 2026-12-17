"use client";

import { usePathname } from "next/navigation";
import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";

import { AUTH_SESSION_EXPIRED_EVENT, bindBrowserSession, notifySessionExpired } from "../../shared/api/browser-session";
import { AuthApiError, type AuthSession, fetchAuthSession, startDemoSession } from "./auth-api";
import { watchDemoDeadline } from "./demo-deadline";
import { isAbortError } from "../../shared/api/abort-error";
import { LoadingButton } from "../../shared/ui/loading-ui";

export type AuthSessionState =
  | { phase: "loading" }
  | { phase: "ready"; session: AuthSession }
  | { phase: "error" };

interface AuthSessionContextValue {
  state: AuthSessionState;
  sessionExpired: boolean;
  recoverSession: () => Promise<SessionRecoveryResult>;
  refreshSession: () => Promise<AuthSession | null>;
  replaceSession: (session: AuthSession, expectedUserId?: string) => boolean;
  enterDemo: (generation: string, signal: AbortSignal) => Promise<AuthSession | null>;
}

type SessionRecoveryResult =
  | "different_account"
  | "not_authenticated"
  | "restored"
  | "unavailable";

type SessionRecoveryFeedback = SessionRecoveryResult | "sign_in_started" | null;

interface AuthSessionProviderProps {
  children: ReactNode;
  initialSession?: AuthSession;
}

const AuthSessionContext = createContext<AuthSessionContextValue | null>(null);

export function AuthSessionProvider({
  children,
  initialSession,
}: AuthSessionProviderProps) {
  const [state, setState] = useState<AuthSessionState>(() =>
    initialSession === undefined
      ? { phase: "loading" }
      : { phase: "ready", session: initialSession },
  );
  const [sessionExpired, setSessionExpired] = useState(false);
  const mountedRef = useRef(true);
  const requestVersionRef = useRef(0);
  const requestControllersRef = useRef(new Set<AbortController>());
  const activeAuthenticatedUserIdRef = useRef(
    initialSession?.status === "authenticated" ? initialSession.user.id : null,
  );
  const interruptedUserIdRef = useRef<string | null>(null);

  const visitor = state.phase === "ready" && state.session.status === "authenticated"
    && state.session.temporary ? state.session : null;
  const visitorId = visitor?.user.id;
  const expiresAt = visitor?.expires_at;
  useLayoutEffect(
    () => visitorId ? bindBrowserSession(expiresAt) : undefined,
    [visitorId, expiresAt],
  );

  const applySession = useCallback((session: AuthSession) => {
    activeAuthenticatedUserIdRef.current =
      session.status === "authenticated" ? session.user.id : null;
    interruptedUserIdRef.current = null;
    setState({ phase: "ready", session });
    setSessionExpired(false);
  }, []);

  const abortPendingRequests = useCallback(() => {
    requestVersionRef.current += 1;
    for (const controller of requestControllersRef.current) {
      controller.abort();
    }
    requestControllersRef.current.clear();
  }, []);

  const beginSessionRequest = useCallback(() => {
    abortPendingRequests();
    const controller = new AbortController();
    requestControllersRef.current.add(controller);
    return { controller, version: requestVersionRef.current };
  }, [abortPendingRequests]);

  const isCurrentRequest = useCallback(
    (controller: AbortController, version: number) =>
      mountedRef.current &&
      !controller.signal.aborted &&
      requestVersionRef.current === version,
    [],
  );

  const replaceSession = useCallback((session: AuthSession, expectedUserId?: string) => {
    if (expectedUserId !== undefined && activeAuthenticatedUserIdRef.current !== expectedUserId) return false;
    abortPendingRequests();
    applySession(session);
    return true;
  }, [abortPendingRequests, applySession]);

  const startSessionRequest = useCallback((expectedVisitorId?: string) => {
    const request = beginSessionRequest();
    const result = (async () => {
      try {
        const session = await fetchAuthSession(request.controller.signal);
        if (!isCurrentRequest(request.controller, request.version)) {
          return null;
        }
        if (expectedVisitorId && (session.status !== "authenticated" ||
            !session.temporary || session.user.id !== expectedVisitorId)) {
          notifySessionExpired();
          return null;
        }
        applySession(session);
        return session;
      } catch (reason: unknown) {
        if (
          isCurrentRequest(request.controller, request.version) &&
          !isAbortError(reason) && !expectedVisitorId
        ) {
          setState({ phase: "error" });
        }
        return null;
      } finally {
        requestControllersRef.current.delete(request.controller);
      }
    })();
    return { controller: request.controller, result };
  }, [applySession, beginSessionRequest, isCurrentRequest]);

  const refreshSession = useCallback(() => {
    // Keep the old tab bound to its visitor while checking the session.
    if (visitorId && sessionExpired) return Promise.resolve(null);
    if (!visitorId) setState({ phase: "loading" });
    return startSessionRequest(visitorId).result;
  }, [startSessionRequest, visitorId, sessionExpired]);

  const enterDemo = useCallback(async (generation: string, signal: AbortSignal) => {
    const request = beginSessionRequest();
    const combined = AbortSignal.any([signal, request.controller.signal]);
    try {
      const session = await startDemoSession(generation, combined);
      if (combined.aborted || !isCurrentRequest(request.controller, request.version)) return null;
      // A suspended tab may process the entry response before its expiry timer.
      if (session.status !== "anonymous" && session.temporary && session.expires_at &&
          Date.parse(session.expires_at) <= Date.now()) {
        throw new AuthApiError("This demo visit has ended.", 409, "demo_entry_expired");
      }
      applySession(session);
      return session;
    } finally {
      requestControllersRef.current.delete(request.controller);
    }
  }, [applySession, beginSessionRequest, isCurrentRequest]);

  const recoverSession = useCallback(async () => {
    const request = beginSessionRequest();
    try {
      const session = await fetchAuthSession(request.controller.signal);
      if (!isCurrentRequest(request.controller, request.version)) {
        return "unavailable";
      }
      if (session.status === "authenticated") {
        if (
          interruptedUserIdRef.current === null ||
          session.user.id !== interruptedUserIdRef.current
        ) {
          return "different_account";
        }
        applySession(session);
        return "restored";
      }
      // An anonymous or incomplete result means sign-in was canceled or is
      // unfinished. Keep the last authenticated UI state and interruption in
      // place; backend authorization still protects every private request.
      return "not_authenticated";
    } catch {
      // Recovery checks are intentionally non-destructive. The existing
      // interrupted state and local editor values remain in place.
      return "unavailable";
    } finally {
      requestControllersRef.current.delete(request.controller);
    }
  }, [applySession, beginSessionRequest, isCurrentRequest]);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortPendingRequests();
    };
  }, [abortPendingRequests]);

  useEffect(() => {
    if (initialSession !== undefined) {
      return;
    }

    const request = startSessionRequest();
    void request.result;
    return () => request.controller.abort();
  }, [initialSession, startSessionRequest]);

  useEffect(() => {
    function handleSessionExpired() {
      // Retain the last authenticated UI state so an editor is never unmounted
      // with unsaved values. The interruption flag pauses recovery-sensitive
      // actions while the API continues enforcing the real session boundary.
      interruptedUserIdRef.current ??= activeAuthenticatedUserIdRef.current;
      if (visitorId) {
        activeAuthenticatedUserIdRef.current = null;
        abortPendingRequests();
      }
      setSessionExpired(true);
    }

    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
    return () => window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, handleSessionExpired);
  }, [abortPendingRequests, visitorId]);

  useEffect(
    () => expiresAt && !sessionExpired ? watchDemoDeadline(expiresAt, notifySessionExpired) : undefined,
    [expiresAt, sessionExpired],
  );

  const value = useMemo(
    () => ({ state, sessionExpired, recoverSession, refreshSession, replaceSession, enterDemo }),
    [recoverSession, refreshSession, replaceSession, sessionExpired, state, enterDemo],
  );

  return (
    <AuthSessionContext.Provider value={value}>
      {children}
    </AuthSessionContext.Provider>
  );
}

export function useAuthSession(): AuthSessionContextValue {
  const context = useContext(AuthSessionContext);
  if (!context) {
    throw new Error("useAuthSession must be used inside AuthSessionProvider.");
  }
  return context;
}

function isDraftCreationRoute(pathname: string): boolean {
  return (
    pathname === "/recipes/new" ||
    (pathname.startsWith("/recipes/") && pathname.endsWith("/fork"))
  );
}

function sessionRecoveryMessage(
  feedback: SessionRecoveryFeedback,
  sameTabSignIn: boolean,
): string {
  if (feedback === null) {
    return sameTabSignIn
      ? "Continue sign-in in this tab. Recipe Lab will retry the same private-draft request when you return."
      : "Open sign-in in a new tab. This page will keep your unsaved work.";
  }
  if (feedback === "sign_in_started") {
    return "Finish signing in in the new tab, then return here.";
  }
  if (feedback === "restored") {
    return "Sign-in restored. Your work is still here.";
  }
  if (feedback === "different_account") {
    return "A different account is signed in. Sign back in as the account that owns this work.";
  }
  if (feedback === "unavailable") {
    return "We couldn’t confirm sign-in yet. Your work is still here.";
  }
  return "Sign-in is not complete. Your work is still here.";
}

export function SessionRecoveryNotice() {
  const pathname = usePathname();
  const { recoverSession, sessionExpired, state } = useAuthSession();
  const temporary = state.phase === "ready" && state.session.status !== "anonymous" && state.session.temporary;
  const sameTabSignIn = !temporary && isDraftCreationRoute(pathname);
  const [checking, setChecking] = useState(false);
  const [dismissed, setDismissed] = useState(false);
  const [feedback, setFeedback] = useState<SessionRecoveryFeedback>(null);
  const checkingRef = useRef(false);
  const noticeRef = useRef<HTMLElement>(null);
  const previousFocusRef = useRef<HTMLElement | null>(null);
  const recoveryStartedRef = useRef(false);
  const wasExpiredRef = useRef(false);

  const restorePreviousFocus = useCallback(() => {
    const previous = previousFocusRef.current;
    if (previous?.isConnected) {
      previous.focus();
    }
  }, []);

  const checkRecovery = useCallback(async () => {
    if (checkingRef.current) {
      return;
    }
    checkingRef.current = true;
    setChecking(true);
    const result = await recoverSession();
    checkingRef.current = false;
    setChecking(false);
    if (result === "restored") {
      recoveryStartedRef.current = false;
      setFeedback(result);
      return;
    }
    setFeedback(result);
    window.setTimeout(() => noticeRef.current?.focus(), 0);
  }, [recoverSession, setFeedback]);

  useEffect(() => {
    if (sessionExpired && !wasExpiredRef.current) {
      previousFocusRef.current =
        document.activeElement instanceof HTMLElement ? document.activeElement : null;
      setDismissed(false);
      setFeedback(null);
      window.setTimeout(() => noticeRef.current?.focus(), 0);
    } else if (!sessionExpired && wasExpiredRef.current) {
      recoveryStartedRef.current = false;
      window.setTimeout(restorePreviousFocus, 0);
    }
    wasExpiredRef.current = sessionExpired;
  }, [restorePreviousFocus, sessionExpired]);

  useEffect(() => {
    if (!sessionExpired) {
      return;
    }
    function handleWindowFocus() {
      if (recoveryStartedRef.current) {
        void checkRecovery();
      }
    }
    window.addEventListener("focus", handleWindowFocus);
    return () => window.removeEventListener("focus", handleWindowFocus);
  }, [checkRecovery, sessionExpired]);

  if (!sessionExpired) {
    return null;
  }

  const returnTo = pathname || "/recipes";
  const signInHref = temporary ? "/sign-in" : `/sign-in?${new URLSearchParams({ return_to: returnTo }).toString()}`;
  const message = temporary
    ? "You can still read unsaved changes in this tab. Starting fresh will not transfer this draft or restore old work. If the demo is resetting, try again in a moment."
    : sessionRecoveryMessage(feedback, sameTabSignIn);

  if (dismissed) {
    return (
      <aside className="session-recovery" role="status" aria-label={temporary ? "Demo ended" : "Sign-in paused"}>
        <div className="session-recovery__inner">
          <span>{temporary ? "This visit has ended. You can still read your work in this tab." : "Sign-in is still required before saving. Your work remains in this tab."}</span>
          <button
            className="button button--secondary"
            type="button"
            onClick={() => {
              setDismissed(false);
              window.setTimeout(() => noticeRef.current?.focus(), 0);
            }}
          >
            {temporary ? "Show demo options" : "Resume sign-in"}
          </button>
        </div>
      </aside>
    );
  }

  return (
    <aside
      ref={noticeRef}
      className="session-recovery"
      role="alert"
      aria-labelledby="session-recovery-title"
      tabIndex={-1}
    >
      <div className="session-recovery__inner">
        <div className="session-recovery__copy">
          <strong id="session-recovery-title">{temporary ? "Your demo visit has ended." : "Your session expired. Your work is still here."}</strong>
          <span>{message}</span>
        </div>
        <div className="session-recovery__actions">
          <a
            className="button button--primary"
            href={signInHref}
            target={sameTabSignIn ? undefined : "_blank"}
            rel={sameTabSignIn ? undefined : "noopener noreferrer"}
            onClick={
              sameTabSignIn || temporary
                ? undefined
                : () => {
                    recoveryStartedRef.current = true;
                    setFeedback("sign_in_started");
                  }
            }
          >
            {temporary ? "Open demo in a new tab" : sameTabSignIn ? "Continue to sign in" : "Sign in in a new tab"}
          </a>
          {sameTabSignIn ? null : (
            <>
              {temporary ? null : <LoadingButton
                className="button button--secondary"
                type="button"
                pending={checking}
                pendingLabel="Checking sign-in…"
                onClick={() => void checkRecovery()}
              >
                Check sign-in
              </LoadingButton>}
              <button
                className="button button--quiet"
                type="button"
                onClick={() => {
                  recoveryStartedRef.current = false;
                  setDismissed(true);
                  window.setTimeout(restorePreviousFocus, 0);
                }}
              >
                {temporary ? "Stay on this page" : "Keep editing for now"}
              </button>
            </>
          )}
        </div>
      </div>
    </aside>
  );
}
