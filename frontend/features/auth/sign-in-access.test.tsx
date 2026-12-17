import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { AuthSessionProvider } from "./auth-session-provider";
import { SignInAccess } from "./sign-in-access";
import { deferred } from "../../tests/support/deferred";

const navigation = vi.hoisted(() => ({ replace: vi.fn(), refresh: vi.fn() }));
vi.mock("next/navigation", () => ({ useRouter: () => navigation }));
const availability = {
  enabled: true, generation_id: "f80a52ee-02ac-479e-a8db-848a2b093638",
  expires_at: "2026-09-17T12:00:00Z", contact_url: "mailto:me@peterbucci.com",
};
const guest = { status: "authenticated", temporary: true, expires_at: availability.expires_at,
  user: { id: "visitor", handle: "demo-visitor", display_name: "Demo visitor" } };

beforeEach(() => {
  vi.setSystemTime(new Date("2026-09-17T11:00:00Z"));
  vi.stubGlobal("navigator", { locks: { request: async (_name: string, _options: unknown, callback: () => unknown) => callback() } });
});
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.clearAllMocks(); });

function show() {
  return render(
    <AuthSessionProvider initialSession={{ status: "anonymous" }}>
      <SignInAccess artwork={<div aria-hidden="true" />} returnTo="/recipes/new" />
    </AuthSessionProvider>,
  );
}

describe("sandbox entry", () => {
  it("shows expiry and privacy notice, then enters the real member workflow", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockResolvedValueOnce(Response.json(guest));
    vi.stubGlobal("fetch", request);
    show();
    const entry = await screen.findByRole("button", { name: "Start the demo" });
    expect(screen.getByRole("heading", { name: "Try Recipe Lab" })).toBeVisible();
    expect(screen.getByText("Explore Recipe Lab for yourself.")).toBeVisible();
    expect(screen.getByText(/please don’t include personal or sensitive information/)).toBeVisible();
    expect(screen.getByText(/Signing out ends access immediately/)).toHaveTextContent(/new account with none of your previous work/);
    expect(screen.queryByText(/No uploads/)).toBeNull();
    expect(screen.getByRole("link", { name: "Contact me@peterbucci.com" }))
      .toHaveAttribute("href", "mailto:me@peterbucci.com");
    expect(screen.getByText(/Thu, Sep 17 at 12:00:00 PM GMT/)).toBeVisible();
    expect(screen.getByText(/at most 24 hours/)).toHaveTextContent(/may reset early/);
    expect(screen.queryByRole("link", { name: "Continue to secure sign in" })).toBeNull();
    fireEvent.click(entry);
    await screen.findByRole("button", { name: "Continue to the app" });
    expect(screen.queryByRole("heading", { name: "Sign in to Recipe Lab" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Keep browsing" })).toBeNull();
    expect(navigation.replace).toHaveBeenCalledWith("/recipes/new");
    const [url, init] = request.mock.calls[2];
    expect(url).toBe("/api/auth/demo");
    const payload = JSON.parse(init.body);
    expect(payload.generation_id).toBe(availability.generation_id);
    expect(payload.entry_key).toMatch(/^[A-Za-z0-9_-]{43}$/);
    expect(sessionStorage.length).toBe(0);
    expect(localStorage.length).toBe(0);
  });

  it("preserves an already active identity without issuing a new one", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability)).mockResolvedValueOnce(Response.json(guest));
    vi.stubGlobal("fetch", request);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    await screen.findByRole("button", { name: "Continue to the app" });
    expect(request).toHaveBeenCalledTimes(2);
  });

  it.each(["demo_generation_changed", "demo_entry_expired"])("rechecks availability before a fresh entry after %s", async (code) => {
    const current = code === "demo_generation_changed" ? {
      ...availability, generation_id: "6772cdcd-93a7-40a0-8c9d-44b53509a481",
      expires_at: "2026-09-18T12:00:00Z",
    } : availability;
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockResolvedValueOnce(Response.json({ error: { code, issues: [] } }, { status: 409 }))
      .mockResolvedValueOnce(Response.json(current))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockResolvedValueOnce(Response.json({ ...guest, expires_at: current.expires_at }));
    vi.stubGlobal("fetch", request);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    const error = await screen.findByRole("alert");
    expect(error).toHaveTextContent(/This demo ended/);
    await waitFor(() => expect(error).toHaveFocus());
    expect(screen.queryByRole("button", { name: "Start the demo" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Continue to secure sign in" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry sign-in options" }));
    const retry = await screen.findByRole("button", { name: "Start the demo" });
    await waitFor(() => expect(retry).toHaveFocus());
    expect(request).toHaveBeenCalledTimes(4);
    expect(request.mock.calls[3][1].method).toBe("GET");
    expect(navigation.replace).not.toHaveBeenCalled();
    fireEvent.click(retry);
    await screen.findByRole("button", { name: "Continue to the app" });
    const original = JSON.parse(request.mock.calls[2][1].body);
    const fresh = JSON.parse(request.mock.calls[5][1].body);
    expect(fresh.entry_key).not.toBe(original.entry_key);
    expect(fresh.generation_id).toBe(current.generation_id);
    expect(navigation.replace).toHaveBeenCalledWith("/recipes/new");
  });

  it("requires a new availability check during maintenance without replaying entry", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockResolvedValueOnce(Response.json({ error: { code: "sandbox_unavailable" } }, { status: 503 }))
      .mockResolvedValueOnce(Response.json(availability));
    vi.stubGlobal("fetch", request);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    const error = await screen.findByRole("alert");
    await waitFor(() => expect(error).toHaveFocus());
    expect(error).toHaveTextContent("unavailable or resetting");
    expect(screen.queryByRole("button", { name: "Start the demo" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Retry sign-in options" }));
    const retry = await screen.findByRole("button", { name: "Start the demo" });
    await waitFor(() => expect(retry).toHaveFocus());
    expect(request.mock.calls.map(([, init]) => init.method)).toEqual(["GET", "GET", "POST", "GET"]);
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("rejects an entry that arrives after the visit expired before the timer ran", async () => {
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockImplementationOnce(async () => {
        vi.setSystemTime(new Date(guest.expires_at));
        return Response.json(guest);
      });
    vi.stubGlobal("fetch", request);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This demo ended.");
    expect(navigation.replace).not.toHaveBeenCalled();
    expect(navigation.refresh).not.toHaveBeenCalled();
  });

  it("drops an in-flight entry when a suspended tab returns after reset", async () => {
    const entry = deferred<Response>();
    const request = vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockReturnValueOnce(entry.promise);
    vi.stubGlobal("fetch", request);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    await screen.findByRole("button", { name: "Starting demo…" });
    await act(async () => { await Promise.resolve(); });
    vi.setSystemTime(new Date(availability.expires_at));
    fireEvent(window, new Event("pageshow"));
    expect(screen.getByRole("alert")).toHaveFocus();
    expect(screen.getByRole("button", { name: "Retry sign-in options" })).toBeVisible();
    expect(request.mock.calls[2][1].signal.aborted).toBe(true);
    await act(async () => entry.resolve(Response.json(guest)));
    expect(navigation.replace).not.toHaveBeenCalled();
    expect(navigation.refresh).not.toHaveBeenCalled();
  });

  it("does not navigate when a delayed entry completes after leaving the page", async () => {
    const entry = deferred<Response>();
    let signal: AbortSignal | undefined;
    vi.stubGlobal("fetch", vi.fn().mockResolvedValueOnce(Response.json(availability))
      .mockResolvedValueOnce(Response.json({ status: "anonymous" }))
      .mockImplementationOnce((_url, init) => { signal = init.signal; return entry.promise; }));
    const view = show();
    fireEvent.click(await screen.findByRole("button", { name: "Start the demo" }));
    await screen.findByRole("button", { name: "Starting demo…" });
    await act(async () => { await Promise.resolve(); });
    view.unmount();
    expect(signal?.aborted).toBe(true);
    await act(async () => entry.resolve(Response.json(guest)));
    expect(navigation.replace).not.toHaveBeenCalled();
  });
});
