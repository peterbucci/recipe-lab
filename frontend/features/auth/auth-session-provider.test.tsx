import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { AUTH_SESSION_EXPIRED_EVENT, CSRF_COOKIE_NAME, memberMutationHeaders } from "../../shared/api/browser-session";
import { fetchAuthSession, startDemoSession, type AuthSession } from "./auth-api";
import { deferred } from "../../tests/support/deferred";
import {
  AuthSessionProvider,
  SessionRecoveryNotice,
  useAuthSession,
} from "./auth-session-provider";

const navigationMocks = vi.hoisted(() => ({
  pathname: "/account/settings",
}));

vi.mock("next/navigation", () => ({
  usePathname: () => navigationMocks.pathname,
}));

vi.mock("./auth-api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("./auth-api")>();
  return { ...actual, fetchAuthSession: vi.fn(), startDemoSession: vi.fn() };
});

const alice = {
  status: "authenticated",
  user: { id: "alice-id", display_name: "Alice Cook", handle: "alice" },
} satisfies AuthSession;

const bob = {
  status: "authenticated",
  user: { id: "bob-id", display_name: "Bob Cook", handle: "bob" },
} satisfies AuthSession;

const fetchAuthSessionMock = vi.mocked(fetchAuthSession);

function SessionProbe() {
  const { refreshSession, replaceSession, sessionExpired, state, enterDemo } = useAuthSession();
  const stateLabel =
    state.phase === "ready"
      ? state.session.status === "authenticated"
        ? `ready:${state.session.user.id}`
        : `ready:${state.session.status}`
      : state.phase;

  return (
    <>
      <output data-testid="session-state">{stateLabel}</output>
      <output data-testid="session-expired">{String(sessionExpired)}</output>
      <button type="button" onClick={() => void refreshSession()}>
        Refresh
      </button>
      <button type="button" onClick={() => replaceSession(bob)}>
        Replace
      </button>
      <button type="button" onClick={() => replaceSession(alice, alice.user.id)}>Complete Alice save</button>
      <button type="button" onClick={() => void enterDemo("generation", new AbortController().signal)}>Demo entry</button>
    </>
  );
}

beforeEach(() => {
  fetchAuthSessionMock.mockReset();
  vi.mocked(startDemoSession).mockReset();
  navigationMocks.pathname = "/account/settings";
});

afterEach(() => {
  vi.useRealTimers();
  document.cookie = `${CSRF_COOKIE_NAME}=; Max-Age=0; Path=/`;
  vi.restoreAllMocks();
});

describe("AuthSessionProvider", () => {
  it("expires an idle demo at its deadline and ignores late refresh and save completions", async () => {
    vi.useFakeTimers({ now: new Date("2026-09-17T11:59:59Z") });
    document.cookie = `${CSRF_COOKIE_NAME}=visitor; Path=/`;
    const refresh = deferred<AuthSession>();
    fetchAuthSessionMock.mockReturnValueOnce(refresh.promise);
    render(
      <AuthSessionProvider initialSession={{ ...alice, temporary: true, expires_at: "2026-09-17T12:00:00Z" }}>
        <SessionProbe />
        <SessionRecoveryNotice />
        <input aria-label="Recipe title" defaultValue="Unsaved recipe" />
      </AuthSessionProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    act(() => { vi.advanceTimersByTime(999); });
    expect(screen.queryByRole("alert")).toBeNull();
    act(() => { vi.advanceTimersByTime(1); });
    act(() => { vi.advanceTimersByTime(0); });
    expect(screen.getByRole("alert", { name: "Your demo visit has ended." })).toHaveFocus();
    expect(screen.getByLabelText("Recipe title")).toHaveValue("Unsaved recipe");
    expect(fetchAuthSessionMock.mock.calls[0][0]?.aborted).toBe(true);
    await act(async () => refresh.resolve(bob));
    fireEvent.click(screen.getByRole("button", { name: "Complete Alice save" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(fetchAuthSessionMock).toHaveBeenCalledOnce();
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:alice-id");
    expect(screen.getByTestId("session-expired")).toHaveTextContent("true");
    act(() => { expect(() => memberMutationHeaders()).toThrow(); });
  });

  it("does not attach a replacement visitor to an old tab on refresh", async () => {
    fetchAuthSessionMock.mockResolvedValueOnce({ ...bob, temporary: true });
    render(
      <AuthSessionProvider initialSession={{ ...alice, temporary: true }}>
        <SessionProbe />
        <SessionRecoveryNotice />
      </AuthSessionProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Your demo visit has ended");
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:alice-id");
  });

  it("ignores a member save that belongs to the account replaced by a fresh visit", () => {
    render(<AuthSessionProvider initialSession={alice}><SessionProbe /></AuthSessionProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    fireEvent.click(screen.getByRole("button", { name: "Complete Alice save" }));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:bob-id");
  });

  it("ignores a late demo entry after account state has changed", async () => {
    const pending = deferred<AuthSession>();
    vi.mocked(startDemoSession).mockReturnValueOnce(pending.promise);
    render(<AuthSessionProvider initialSession={{ status: "anonymous" }}><SessionProbe /></AuthSessionProvider>);
    fireEvent.click(screen.getByRole("button", { name: "Demo entry" }));
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    await act(async () => pending.resolve(alice));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:bob-id");
  });

  it("does not promise identity recovery to an expired temporary visitor", () => {
    render(<AuthSessionProvider initialSession={{ ...alice, temporary: true, expires_at: "2026-09-17T12:00:00Z" }}><SessionRecoveryNotice /></AuthSessionProvider>);
    act(() => window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT)));
    expect(screen.getByRole("alert")).toHaveTextContent("Starting fresh will not transfer this draft");
    expect(screen.queryByRole("button", { name: "Check sign-in" })).toBeNull();
    const link = screen.getByRole("link", { name: "Open demo in a new tab" });
    expect(link).toHaveAttribute("href", "/sign-in");
    expect(link).toHaveAttribute("target", "_blank");
    fireEvent.click(link);
    act(() => window.dispatchEvent(new Event("focus")));
    expect(fetchAuthSessionMock).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Stay on this page" }));
    fireEvent.click(screen.getByRole("button", { name: "Show demo options" }));
    expect(screen.getByRole("alert")).toHaveTextContent("Your demo visit has ended");
  });

  it("blocks a stale temporary tab from sending a mutation as a replacement visitor", () => {
    document.cookie = `${CSRF_COOKIE_NAME}=first; Path=/`;
    const { unmount } = render(
      <AuthSessionProvider initialSession={{ ...alice, temporary: true }}>
        <SessionProbe />
      </AuthSessionProvider>,
    );
    expect(memberMutationHeaders()["X-CSRF-Token"]).toBe("first");
    document.cookie = `${CSRF_COOKIE_NAME}=fresh; Path=/`;
    act(() => {
      expect(() => memberMutationHeaders()).toThrow();
    });
    expect(screen.getByTestId("session-expired")).toHaveTextContent("true");
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:alice-id");
    unmount();
    expect(memberMutationHeaders()["X-CSRF-Token"]).toBe("fresh");
  });

  it("loads the initial session", async () => {
    fetchAuthSessionMock.mockResolvedValueOnce(alice);

    render(
      <AuthSessionProvider>
        <SessionProbe />
      </AuthSessionProvider>,
    );

    expect(screen.getByTestId("session-state")).toHaveTextContent("loading");
    await waitFor(() => {
      expect(screen.getByTestId("session-state")).toHaveTextContent(
        "ready:alice-id",
      );
    });
  });

  it("exposes an error state when the initial session cannot load", async () => {
    fetchAuthSessionMock.mockRejectedValueOnce(new Error("network unavailable"));

    render(
      <AuthSessionProvider>
        <SessionProbe />
      </AuthSessionProvider>,
    );

    await waitFor(() => {
      expect(screen.getByTestId("session-state")).toHaveTextContent("error");
    });
  });

  it("aborts the initial request when it unmounts", () => {
    let requestSignal: AbortSignal | undefined;
    fetchAuthSessionMock.mockImplementationOnce((signal) => {
      requestSignal = signal;
      return new Promise<AuthSession>(() => undefined);
    });

    const { unmount } = render(
      <AuthSessionProvider>
        <SessionProbe />
      </AuthSessionProvider>,
    );

    expect(requestSignal?.aborted).toBe(false);
    unmount();
    expect(requestSignal?.aborted).toBe(true);
  });

  it("lets the newest overlapping refresh win", async () => {
    const first = deferred<AuthSession>();
    const second = deferred<AuthSession>();
    fetchAuthSessionMock
      .mockImplementationOnce(() => first.promise)
      .mockImplementationOnce(() => second.promise);

    render(
      <AuthSessionProvider initialSession={{ status: "anonymous" }}>
        <SessionProbe />
      </AuthSessionProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));

    await act(async () => second.resolve(alice));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:alice-id");

    await act(async () => first.resolve(bob));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:alice-id");
  });

  it("does not let a pending refresh overwrite an explicitly replaced session", async () => {
    const pending = deferred<AuthSession>();
    fetchAuthSessionMock.mockImplementationOnce(() => pending.promise);

    render(
      <AuthSessionProvider initialSession={alice}>
        <SessionProbe />
      </AuthSessionProvider>,
    );

    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    fireEvent.click(screen.getByRole("button", { name: "Replace" }));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:bob-id");

    await act(async () => pending.resolve(alice));
    expect(screen.getByTestId("session-state")).toHaveTextContent("ready:bob-id");
  });

  it("recovers after focus and removes its window listeners on unmount", async () => {
    const addEventListener = vi.spyOn(window, "addEventListener");
    const removeEventListener = vi.spyOn(window, "removeEventListener");
    fetchAuthSessionMock.mockResolvedValueOnce(alice);

    const { unmount } = render(
      <AuthSessionProvider initialSession={alice}>
        <SessionRecoveryNotice />
      </AuthSessionProvider>,
    );

    act(() => window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT)));
    fireEvent.click(screen.getByRole("link", { name: "Sign in in a new tab" }));

    const expiredListener = addEventListener.mock.calls.find(
      ([type]) => type === AUTH_SESSION_EXPIRED_EVENT,
    )?.[1];
    const focusListener = addEventListener.mock.calls.find(
      ([type]) => type === "focus",
    )?.[1];
    expect(expiredListener).toBeDefined();
    expect(focusListener).toBeDefined();

    act(() => window.dispatchEvent(new Event("focus")));
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());

    unmount();
    expect(removeEventListener).toHaveBeenCalledWith(
      AUTH_SESSION_EXPIRED_EVENT,
      expiredListener,
    );
    expect(removeEventListener).toHaveBeenCalledWith("focus", focusListener);
  });

  it("keeps recovery instructions and actions aligned with the current pathname", async () => {
    const { rerender } = render(
      <AuthSessionProvider initialSession={alice}>
        <SessionRecoveryNotice />
      </AuthSessionProvider>,
    );

    act(() => window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT)));

    const interruption = await screen.findByRole("alert", {
      name: "Your session expired. Your work is still here.",
    });
    expect(interruption).toHaveTextContent(
      "Open sign-in in a new tab. This page will keep your unsaved work.",
    );
    expect(
      screen.getByRole("link", { name: "Sign in in a new tab" }),
    ).toHaveAttribute("target", "_blank");

    navigationMocks.pathname = "/recipes/new";
    rerender(
      <AuthSessionProvider initialSession={alice}>
        <SessionRecoveryNotice />
      </AuthSessionProvider>,
    );

    expect(interruption).toHaveTextContent(
      "Continue sign-in in this tab. Recipe Lab will retry the same private-draft request when you return.",
    );
    const signIn = screen.getByRole("link", { name: "Continue to sign in" });
    expect(signIn).toHaveAttribute("href", "/sign-in?return_to=%2Frecipes%2Fnew");
    expect(signIn).not.toHaveAttribute("target");
  });

  it("rejects use outside its provider", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);

    expect(() => render(<SessionProbe />)).toThrow(
      "useAuthSession must be used inside AuthSessionProvider.",
    );
  });
});
