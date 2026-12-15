import { act, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderToString } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthSession } from "../../features/auth/auth-api";
import { AuthSessionProvider, useAuthSession } from "../../features/auth/auth-session-provider";
import { fetchRecipeViewerStates } from "../../features/recipes/shared/interaction-api";
import { alice, catalog, fork, original } from "../../features/recipes/shared/recipe-test-support";
import { AUTH_SESSION_EXPIRED_EVENT } from "../../shared/api/browser-session";
import { HomeRecipeShelf } from "./home-recipe-shelf";

vi.mock("../../features/recipes/shared/interaction-api", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../../features/recipes/shared/interaction-api")>()),
  fetchRecipeViewerStates: vi.fn(async (ids: string[]) =>
    ids.map((recipe_version_id) => ({
      recipe_version_id, saved: false, rating: null, can_revise: false,
    })),
  ),
}));

const member = { status: "authenticated", user: alice } as const;
const otherMember = { status: "authenticated", user: catalog } as const;
const featured = { items: [original({ title: "Garlic Chicken" })] };
const pasta = { ...fork(), title: "Garlic Pasta" };
const request = vi.fn<typeof fetch>();
const settingsRequest = vi.fn<typeof fetch>();
const settings = {
  revision: "a".repeat(64),
  personalized: true, contribute: false, track_displays: false, collection_enabled: false,
  hidden: [], featured_receipt: null, featured_version_ids: [],
};
const tracked = {
  ...settings, collection_enabled: true, track_displays: true,
  featured_receipt: "featured", featured_version_ids: [featured.items[0].id],
};
const empty = () => new Response(null, { status: 204 });

function response(
  mode: "disabled" | "featured" | "for_you" = "for_you",
  title = pasta.title,
  receipt: string | null = mode === "for_you" ? "ordered" : null,
) {
  return Response.json({
    version: 1, receipt,
    strategy: "baseline-v1",
    mode,
    items: mode === "for_you"
      ? [{ recipe: { ...pasta, title }, reason_code: "similar_saved" }]
      : [],
  });
}

function SessionControls() {
  const { replaceSession } = useAuthSession();
  return (
    <>
      <button onClick={() => replaceSession(otherMember)}>Switch accounts</button>
      <button onClick={() => replaceSession({ status: "anonymous" })}>Sign out</button>
    </>
  );
}

async function renderShelf(initialSession: AuthSession = member, enabled = true) {
  await act(async () => {
    render(
      <AuthSessionProvider initialSession={initialSession}>
        <HomeRecipeShelf enabled={enabled} featured={featured} />
        <SessionControls />
      </AuthSessionProvider>,
    );
  });
}

function forYou() {
  return screen.getByRole("button", { name: "For you" });
}

function expectFeatured() {
  expect(screen.getByRole("link", { name: "Garlic Chicken" })).toHaveAttribute(
    "href", `/recipes/current/${featured.items[0].recipe_id}`,
  );
  expect(screen.queryByText("Garlic Pasta")).not.toBeInTheDocument();
}

beforeEach(() => {
  request.mockReset();
  settingsRequest.mockReset().mockImplementation(async () => Response.json(settings));
  vi.stubGlobal("fetch", (path: string, options: RequestInit) =>
    path === "/api/my/recommendations/settings"
      ? settingsRequest(path, options) : request(path, options));
  document.cookie = "recipe_lab_csrf=test-token; path=/";
});

afterEach(() => {
  document.cookie = "recipe_lab_csrf=; Max-Age=0; path=/";
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("Home recipe shelf", () => {
  it("renders only public Featured cards before session resolution", () => {
    const html = renderToString(
      <AuthSessionProvider>
        <HomeRecipeShelf enabled featured={featured} />
      </AuthSessionProvider>,
    );
    expect(html).toContain("Garlic Chicken");
    expect(html).not.toContain("For you");
    expect(settingsRequest).not.toHaveBeenCalled();
    expect(request).not.toHaveBeenCalled();
  });

  it("hydrates a delayed public shelf when the member session is already ready", async () => {
    const container = document.body.appendChild(document.createElement("div"));
    const shelf = <HomeRecipeShelf enabled featured={featured} />;
    container.innerHTML = renderToString(<AuthSessionProvider>{shelf}</AuthSessionProvider>);
    const onRecoverableError = vi.fn();

    await act(async () => {
      render(
        <AuthSessionProvider initialSession={member}>{shelf}</AuthSessionProvider>,
        { container, hydrate: true, onRecoverableError },
      );
    });

    expect(onRecoverableError).not.toHaveBeenCalled();
    expectFeatured();
    expect(forYou()).toHaveAttribute("aria-pressed", "false");
    expect(settingsRequest).toHaveBeenCalledOnce();
    expect(request).not.toHaveBeenCalled();
  });

  it.each([
    [member, false],
    [{ status: "anonymous" }, true],
    [{ status: "onboarding_required", user: alice }, true],
    [{ ...member, temporary: true }, true],
  ] satisfies [AuthSession, boolean][])("keeps discovery public for %o with enabled=%s", async (session, enabled) => {
    await renderShelf(session, enabled);
    expect(settingsRequest).not.toHaveBeenCalled();
    expectFeatured();
    expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it("keeps one grid, announces loading, and exposes a keyboard-accessible reason and exact edition", async () => {
    const user = userEvent.setup();
    const pending = Promise.withResolvers<Response>();
    request.mockReturnValueOnce(pending.promise);
    await renderShelf();
    const grid = screen.getByRole("list", { name: "Featured recipes" });
    const heading = screen.getByRole("heading", { level: 1 });
    expect(screen.getByRole("button", { name: "Featured", pressed: true })).toBeVisible();
    expect(request).not.toHaveBeenCalled();

    await user.tab();
    await user.tab();
    expect(forYou()).toHaveFocus();
    await user.keyboard("{Enter}");
    const status = screen.getByRole("status");
    expect(status).toHaveTextContent("Finding recipes for you");
    expect(status).toHaveClass("visually-hidden");
    expect(forYou()).toHaveFocus();
    expect(forYou()).toHaveAttribute("aria-busy", "true");
    expect(forYou().querySelector(".loading-spinner")).toBeInTheDocument();
    expect(grid).toHaveAttribute("aria-busy", "true");
    expectFeatured();

    await act(async () => pending.resolve(response()));
    expect(forYou()).toHaveFocus();
    expect(forYou()).toHaveAttribute("aria-busy", "false");
    expect(forYou().querySelector(".loading-spinner")).not.toBeInTheDocument();
    expect(status).toHaveTextContent("Showing recipes for you.");
    expect(forYou()).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("heading", { level: 1 })).toBe(heading);
    expect(screen.getByRole("list", { name: "Recipes for you" })).toBe(grid);
    expect(grid).toHaveAttribute("aria-busy", "false");
    expect(screen.getByRole("link", { name: "Garlic Pasta" })).toHaveAttribute(
      "href", `/recipes/${pasta.id}`,
    );
    expect(fetchRecipeViewerStates).toHaveBeenLastCalledWith([pasta.id], expect.any(AbortSignal));
    const reason = screen.getByRole("button", { name: "Why this recipe?" });
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    await user.tab(); // For you settings
    await user.tab(); // View all
    await user.tab(); // Thumbnail info comes before the source and save controls.
    expect(reason).toHaveFocus();
    expect(reason).toHaveAccessibleDescription("Uses an ingredient from a recipe you saved.");
    expect(screen.getByRole("tooltip")).toBeVisible();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(reason).toHaveFocus();
    await user.keyboard("{Enter}");
    expect(screen.getByRole("tooltip")).toBeVisible();
    await user.tab();
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Featured" }));
    expectFeatured();
    expect(screen.getByRole("list")).toBe(grid);
  });

  it.each([
    ["similar_method", "Shares a cooking method with a recipe in your history."],
    ["similar_category", "Shares a category with a recipe in your history."],
    ["related_recipe", "Belongs to the same family as a recipe in your history."],
  ])("explains %s without attributing a specific interaction to the cook", async (code, text) => {
    request.mockResolvedValueOnce(Response.json({
      version: 1, strategy: "content-v2", mode: "for_you", receipt: "signed-v2",
      items: [{ recipe: pasta, reason_code: code, reason: "Other cooks loved this." }],
    }));
    await renderShelf();
    fireEvent.click(forYou());
    const reason = await screen.findByRole("button", { name: "Why this recipe?" });
    fireEvent.focus(reason);
    expect(reason).toHaveAccessibleDescription(text);
    expect(screen.getByRole("tooltip")).toHaveTextContent(text);
    expect(screen.queryByText("Other cooks loved this.")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Not interested in Garlic Pasta" })).toBeVisible();
  });

  it("keeps the explanation visible when the pointer moves from the icon to the tip", async () => {
    const user = userEvent.setup();
    request.mockResolvedValueOnce(response());
    await renderShelf();
    expect(screen.queryByRole("button", { name: "Why this recipe?" })).not.toBeInTheDocument();
    await user.click(forYou());
    const reason = await screen.findByRole("button", { name: "Why this recipe?" });
    await user.hover(reason);
    const tip = screen.getByRole("tooltip");
    expect(screen.getByText("Why this recipe?")).toBeVisible();
    expect(tip).toHaveTextContent(/^Why this recipe\?/);
    expect(tip).toHaveTextContent("Uses an ingredient from a recipe you saved.");
    await user.hover(tip);
    expect(tip).toBeVisible();
    await user.unhover(tip);
    expect(tip).not.toBeVisible();
    await user.hover(reason);
    await user.keyboard("{Escape}");
    expect(tip).not.toBeVisible();
    expect(forYou()).toHaveFocus();
  });

  it("toggles the explanation on tap and dismisses it on an outside tap", async () => {
    const user = userEvent.setup();
    request.mockResolvedValueOnce(response());
    await renderShelf();
    await user.click(forYou());
    const reason = await screen.findByRole("button", { name: "Why this recipe?" });
    const tap = (target: Element) => user.pointer({ keys: "[TouchA]", target });
    await tap(reason);
    expect(screen.getByRole("tooltip")).toBeVisible();
    await tap(reason);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    await tap(reason);
    expect(screen.getByRole("tooltip")).toBeVisible();
    await tap(document.body);
    expect(screen.queryByRole("tooltip")).not.toBeInTheDocument();
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("falls back in place for missing evidence and errors, then retries on demand", async () => {
    request.mockResolvedValueOnce(response("featured"))
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(response());
    await renderShelf();

    fireEvent.click(forYou());
    expect(await screen.findByText(/No matches yet/)).toHaveAttribute("role", "status");
    expect(screen.getByRole("status")).not.toHaveClass("visually-hidden");
    expectFeatured();
    expect(screen.getByRole("button", { name: "Featured", pressed: true })).toBeVisible();
    fireEvent.click(forYou());
    expect(await screen.findByText(/couldn't load suggestions/)).toHaveAttribute("role", "status");
    expect(screen.getByRole("status")).not.toHaveClass("visually-hidden");
    expectFeatured();
    expect(screen.getByRole("link", { name: "View all" })).toHaveAttribute("href", "/recipes");
    fireEvent.click(forYou());
    expect(await screen.findByText("Garlic Pasta")).toBeVisible();
  });

  it("leaves Featured usable if the request exceeds 1.5 seconds", async () => {
    vi.useFakeTimers();
    request.mockImplementationOnce((_input, init) => new Promise((_resolve, reject) => {
      init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
    }));
    await renderShelf();
    fireEvent.click(forYou());
    await act(async () => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByText(/couldn't load suggestions/)).toBeVisible();
    expectFeatured();
    expect(screen.getByRole("button", { name: "Featured", pressed: true })).toBeVisible();
  });

  it("removes the optional switch on rollback and preserves keyboard focus", async () => {
    request.mockResolvedValueOnce(response("disabled"));
    await renderShelf();
    forYou().focus();
    await userEvent.keyboard("{Enter}");
    expect(screen.queryByRole("group", { name: "Choose recipes" })).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: "View all" })).toHaveFocus();
    expectFeatured();
  });

  it("aborts an old account's request and ignores its response after switching", async () => {
    const delayed = Promise.withResolvers<Response>();
    request.mockReturnValueOnce(delayed.promise)
      .mockResolvedValueOnce(response("for_you", "Fresh Salsa"));
    await renderShelf();
    fireEvent.click(forYou());
    await act(async () => { fireEvent.click(screen.getByText("Switch accounts")); });
    expect(request.mock.calls[0][1]?.signal?.aborted).toBe(true);
    expectFeatured();
    fireEvent.click(forYou());
    expect(await screen.findByText("Fresh Salsa")).toBeVisible();
    await act(async () => delayed.resolve(response()));
    expect(screen.getByText("Fresh Salsa")).toBeVisible();
    expect(screen.queryByText("Garlic Pasta")).not.toBeInTheDocument();
  });

  it.each(["switch", "sign out", "expiry"])("clears a visible suggestion on %s", async (change) => {
    request.mockResolvedValueOnce(response());
    await renderShelf();
    fireEvent.click(forYou());
    expect(await screen.findByText("Garlic Pasta")).toBeVisible();
    if (change === "expiry") {
      act(() => { window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT)); });
    } else {
      await act(async () => {
        fireEvent.click(screen.getByText(change === "switch" ? "Switch accounts" : "Sign out"));
      });
    }
    expectFeatured();
    if (change !== "switch") {
      expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    }
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("clears a suspended tab and checks its session on resume before offering For you", async () => {
    request.mockResolvedValueOnce(response()).mockResolvedValueOnce(Response.json(otherMember));
    await renderShelf();
    fireEvent.click(forYou());
    expect(await screen.findByText("Garlic Pasta")).toBeVisible();
    act(() => { window.dispatchEvent(new Event("pagehide")); });
    expectFeatured();
    await act(async () => { window.dispatchEvent(new Event("pageshow")); });
    expect(request.mock.calls.map(([path]) => path)).toEqual([
      "/api/my/recommendations?limit=4", "/api/auth/session",
    ]);
    expectFeatured();
    expect(forYou()).toHaveAttribute("aria-pressed", "false");
  });
});

async function advance(ms: number) {
  await act(() => vi.advanceTimersByTimeAsync(ms));
}

function keyboardFocus(link: HTMLElement) {
  // jsdom doesn't implement keyboard modality for :focus-visible on links.
  const matches = link.matches.bind(link);
  vi.spyOn(link, "matches").mockImplementation((selector) =>
    selector === ":focus-visible" ? document.activeElement === link : matches(selector));
  act(() => link.focus());
}

function captureVisibility() {
  vi.useFakeTimers();
  const focused = vi.spyOn(document, "hasFocus").mockReturnValue(true);
  const observers = new Map<Element, (ratio: number) => void>();
  const queued: number[] = [];
  vi.stubGlobal("IntersectionObserver", class {
    card?: Element;
    constructor(private emit: (entries: Partial<IntersectionObserverEntry>[]) => void) {}
    takeRecords() {
      return queued.splice(0).map((ratio) => ({ isIntersecting: ratio > 0, intersectionRatio: ratio }));
    }
    observe(card: Element) {
      this.card = card;
      observers.set(card, (ratio) => this.emit([{
        target: card, isIntersecting: ratio > 0, intersectionRatio: ratio,
      }]));
    }
    disconnect() {
      if (this.card) observers.delete(this.card);
    }
  });
  return {
    observers, focused, queued,
    show(ratio: number, position = 0) {
      const card = screen.getByRole("list").children[position];
      const emit = observers.get(card);
      if (!emit) throw new Error("Expected an observed recipe.");
      emit(ratio);
    },
  };
}

describe("Recommendation pilot controls and estimated displays", () => {
  it("leaves serving and collection off until the member opts in and clears cards on opt-out", async () => {
    const user = userEvent.setup();
    const off = { ...settings, personalized: false };
    settingsRequest.mockResolvedValueOnce(Response.json(off))
      .mockResolvedValueOnce(Response.json(settings)).mockResolvedValueOnce(Response.json(off));
    await renderShelf();
    expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();

    const toggle = async () => {
      await user.click(screen.getByRole("button", { name: "For you settings" }));
      await user.click(screen.getByRole("checkbox", { name: "Personalize recipe suggestions" }));
      await user.click(screen.getByRole("button", { name: "Save changes" }));
    };
    await toggle();
    request.mockResolvedValueOnce(response());
    await user.click(forYou());
    expect(await screen.findByText("Garlic Pasta")).toBeVisible();
    expect(screen.getByRole("button", { name: /Not interested in Garlic Pasta/ })).toBeVisible();
    await toggle();
    expectFeatured();
    expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    expect(request).toHaveBeenCalledOnce();
  });

  it("keeps the settings slot mounted while waiting for the member's choices", async () => {
    const pending = Promise.withResolvers<Response>();
    settingsRequest.mockReturnValueOnce(pending.promise);
    await renderShelf();
    const slot = screen.getByRole("region", { name: "Featured recipes" })
      .querySelector(".home-shelf-settings");
    expect(slot).toBeEmptyDOMElement();
    expectFeatured();
    expect(request).not.toHaveBeenCalled();
    await act(async () => pending.resolve(Response.json(settings)));
    expect(slot).toContainElement(screen.getByRole("button", { name: "For you settings" }));
    expect(forYou()).toHaveAttribute("aria-pressed", "false");
  });

  it("discards delayed preferences after an account switch", async () => {
    const old = Promise.withResolvers<Response>();
    settingsRequest.mockReturnValueOnce(old.promise)
      .mockResolvedValueOnce(Response.json({ ...settings, personalized: false }));
    await renderShelf();
    await act(async () => { fireEvent.click(screen.getByText("Switch accounts")); });
    expect(settingsRequest.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await act(async () => old.resolve(Response.json(tracked)));
    expectFeatured();
    expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it.each([
    { collection_enabled: false, track_displays: false, contribute: false },
    { collection_enabled: true, track_displays: false, contribute: false },
    { collection_enabled: true, track_displays: false, contribute: true },
    { collection_enabled: false, track_displays: true, contribute: true },
  ])("dismisses and restores without observing or logging either shelf %o", async (choices) => {
    const { observers } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json({ ...settings, ...choices }));
    request.mockResolvedValueOnce(response())
      .mockResolvedValueOnce(empty()).mockResolvedValueOnce(empty());
    await renderShelf();
    expect(observers.size).toBe(0);
    expect(screen.queryByRole("button", { name: /Not interested/ })).not.toBeInTheDocument();
    await act(async () => { fireEvent.click(forYou()); });
    expect(observers.size).toBe(0);
    const dismiss = screen.getByRole("button", { name: "Not interested in Garlic Pasta" });
    await act(async () => { fireEvent.click(dismiss); });
    expect(screen.getByText("Recipe hidden")).toBeVisible();
    expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual({
      receipt: "ordered", recipe_version_id: pasta.id, position: 0,
    });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Undo" })); });
    expect(screen.getByRole("link", { name: pasta.title })).toBeVisible();
    await advance(2000);
    expect(request.mock.calls.map(([url]) => url)).toEqual([
      "/api/my/recommendations?limit=4",
      "/api/my/recommendations/dismissals",
      `/api/my/recommendations/dismissals/${pasta.recipe_id}`,
    ]);
  });

  it("cancels tracking when consent is withdrawn and still offers feedback on fresh suggestions", async () => {
    const { observers, show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked))
      .mockResolvedValueOnce(Response.json({
        ...settings, revision: "b".repeat(64), collection_enabled: true,
      }));
    request.mockResolvedValueOnce(response())
      .mockResolvedValueOnce(response("for_you", pasta.title, "fresh"))
      .mockResolvedValueOnce(empty());
    await renderShelf();
    await act(async () => { fireEvent.click(forYou()); });
    show(1);
    await advance(900);
    fireEvent.click(screen.getByRole("button", { name: "For you settings" }));
    fireEvent.click(screen.getByRole("checkbox", { name: "Track recipe displays" }));
    await act(async () => { fireEvent.click(screen.getByText("Save changes")); });
    expectFeatured();
    expect(observers.size).toBe(0);
    await act(async () => { fireEvent.click(forYou()); });
    expect(observers.size).toBe(0);
    await advance(2000);
    expect(request).toHaveBeenCalledTimes(2);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /Not interested in Garlic Pasta/ }));
    });
    expect(request.mock.calls[2][0]).toBe("/api/my/recommendations/dismissals");
    expect(JSON.parse(String(request.mock.calls[2][1]?.body)).receipt).toBe("fresh");
  });

  it("still shows an unsigned suggestion without enabling feedback or display logging", async () => {
    const { observers } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(response("for_you", pasta.title, null));
    await renderShelf();
    await act(async () => { fireEvent.click(forYou()); });
    expect(screen.getByRole("link", { name: pasta.title })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Not interested/ })).not.toBeInTheDocument();
    expect(observers.size).toBe(0);
    expect(request).toHaveBeenCalledOnce();
  });

  it("never acknowledges stale Featured positions or collects while disabled", async () => {
    const { observers } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json({ ...tracked, featured_version_ids: [pasta.id] }));
    await renderShelf();
    expect(observers.size).toBe(0);
    await act(async () => { fireEvent.click(screen.getByText("Switch accounts")); });
    request.mockResolvedValueOnce(response("for_you", pasta.title, "unexpected"));
    await act(async () => { fireEvent.click(forYou()); });
    expect(observers.size).toBe(0);
    await advance(2000);
    expect(request).toHaveBeenCalledOnce();
  });

  it("requires a continuous active second at 50% visibility, including Featured", async () => {
    const { show, focused } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(empty());
    await renderShelf();
    show(0.49);
    await advance(1200);
    show(0.5);
    await advance(700);
    show(0.4);
    show(1);
    await advance(600);
    focused.mockReturnValue(false);
    fireEvent.blur(window);
    await advance(1200);
    focused.mockReturnValue(true);
    fireEvent.focus(window);
    await advance(999);
    expect(request).not.toHaveBeenCalled();
    await advance(1);
    expect(request).toHaveBeenCalledOnce();
    expect(request.mock.calls[0][0]).toBe("/api/my/recommendations/displays");
    expect(JSON.parse(String(request.mock.calls[0][1]?.body))).toEqual({
      receipt: "featured", recipe_version_id: featured.items[0].id, position: 0,
    });
    expect(screen.queryByRole("button", { name: /Not interested/ })).not.toBeInTheDocument();
  });

  it("starts a fresh second after queued exit and re-entry at the threshold", async () => {
    const { show, queued } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(empty());
    await renderShelf();
    show(1);
    queued.push(0.49, 0.5);
    await advance(1999);
    expect(request).not.toHaveBeenCalled();
    await advance(1);
    expect(request).toHaveBeenCalledOnce();
  });

  it("does not count time underneath settings or when keyboard focus has left the card", async () => {
    const { show, observers } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(empty());
    await renderShelf();
    const link = screen.getByRole("link", { name: "Garlic Chicken" });
    show(0.2);
    keyboardFocus(link);
    await advance(900);
    act(() => forYou().focus());
    await advance(1000);
    show(1);
    await advance(900);
    fireEvent.click(screen.getByRole("button", { name: "For you settings" }));
    expect(observers.size).toBe(0);
    await advance(1200);
    fireEvent.click(screen.getByRole("button", { name: "Close settings" }));
    show(1);
    await advance(999);
    expect(request).not.toHaveBeenCalled();
    await advance(1);
    expect(request).toHaveBeenCalledOnce();
  });

  it("does not count a clicked card that retains focus after scrolling away", async () => {
    const { show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(empty());
    await renderShelf();
    const link = screen.getByRole("link", { name: "Garlic Chicken" });
    show(1);
    fireEvent.pointerDown(link);
    act(() => link.focus());
    await advance(900);
    show(0);
    expect(link).toHaveFocus();
    await advance(1200);
    expect(request).not.toHaveBeenCalled();
    show(0.5);
    await advance(1000);
    expect(request).toHaveBeenCalledOnce();
  });

  it("preserves a dismissal if preferences changed in a different tab", async () => {
    settingsRequest.mockResolvedValueOnce(Response.json({
      ...tracked, hidden: [{ recipe_id: pasta.recipe_id, title: pasta.title }],
    }));
    request.mockResolvedValueOnce(response("for_you", pasta.title, "ordered"))
      .mockResolvedValueOnce(new Response(null, { status: 412 }));
    await renderShelf();
    await act(async () => { fireEvent.click(forYou()); });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Undo" })); });
    expect(screen.getByRole("alert")).toHaveTextContent(/Settings changed/);
    expect(screen.queryByRole("link", { name: pasta.title })).not.toBeInTheDocument();
  });

  it("allows immediate dismissal even when display collection fails", async () => {
    const { show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockResolvedValueOnce(response())
      .mockResolvedValueOnce(new Response(null, { status: 503 }))
      .mockResolvedValueOnce(empty());
    await renderShelf();
    await act(async () => { fireEvent.click(forYou()); });
    const dismiss = screen.getByRole("button", { name: /Not interested in Garlic Pasta/ });
    show(1);
    await advance(1000);
    expect(request.mock.calls[1][0]).toBe("/api/my/recommendations/displays");
    await act(async () => { fireEvent.click(dismiss); });
    expect(request.mock.calls[2][0]).toBe("/api/my/recommendations/dismissals");
    expect(screen.getByText("Recipe hidden")).toBeVisible();
    await advance(2000);
    expect(request).toHaveBeenCalledTimes(3);
  });

  it("acknowledges only the focused position and allows feedback while it is pending", async () => {
    const { show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    const confirmation = Promise.withResolvers<Response>();
    request.mockResolvedValueOnce(Response.json({
      version: 1, strategy: "baseline-v1", mode: "for_you", receipt: "ordered",
      items: [
        { recipe: featured.items[0], reason_code: "similar_rated" },
        { recipe: pasta, reason_code: "similar_saved" },
      ],
    })).mockReturnValueOnce(confirmation.promise)
      .mockResolvedValueOnce(empty()).mockResolvedValueOnce(empty());
    await renderShelf();
    await act(async () => { fireEvent.click(forYou()); });
    show(0.2, 0);
    show(0.2, 1);
    const link = screen.getByRole("link", { name: "Garlic Pasta" });
    keyboardFocus(link);
    await advance(999);
    expect(request).toHaveBeenCalledOnce();
    await advance(1);
    expect(request).toHaveBeenCalledTimes(2);
    const evidence = { receipt: "ordered", recipe_version_id: pasta.id, position: 1 };
    expect(JSON.parse(String(request.mock.calls[1][1]?.body))).toEqual(evidence);
    expect(screen.getAllByRole("button", { name: /Not interested/ })).toHaveLength(2);
    const dismiss = screen.getByRole("button", { name: /Not interested in Garlic Pasta/ });
    await act(async () => { dismiss.focus(); fireEvent.click(dismiss); });
    expect(request.mock.calls[2][0]).toBe("/api/my/recommendations/dismissals");
    expect(JSON.parse(String(request.mock.calls[2][1]?.body))).toEqual(evidence);
    await act(async () => confirmation.resolve(empty()));
    expect(link).not.toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    const undo = screen.getByRole("button", { name: "Undo" });
    expect(undo).toHaveFocus();
    await act(async () => { fireEvent.click(undo); });
    expect(request.mock.calls[3][0]).toBe(`/api/my/recommendations/dismissals/${pasta.recipe_id}`);
    expect(request.mock.calls[3][1]?.method).toBe("DELETE");
    expect(new Headers(request.mock.calls[3][1]?.headers).get("If-Match"))
      .toBe(`"${tracked.revision}"`);
    expect(screen.getByRole("link", { name: "Garlic Pasta" })).toBeVisible();
    expect(screen.queryByRole("button", { name: /Not interested in Garlic Pasta/ })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Not interested in Garlic Chicken/ })).toBeVisible();
  });

  it.each([[503, 2], [409, 1]])("bounds retries for HTTP %i", async (status, calls) => {
    const { show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    request.mockImplementation(async () => new Response(null, { status }));
    await renderShelf();
    show(1);
    await advance(1000);
    expect(request).toHaveBeenCalledOnce();
    await advance(3000);
    expect(request).toHaveBeenCalledTimes(calls);
    if (calls === 2) expect(request.mock.calls[0][1]?.body).toBe(request.mock.calls[1][1]?.body);
  });

  it("cancels pending display timers on suspension", async () => {
    const { show } = captureVisibility();
    settingsRequest.mockResolvedValueOnce(Response.json(tracked));
    await renderShelf();
    show(1);
    await advance(900);
    act(() => { window.dispatchEvent(new Event("pagehide")); });
    await advance(1500);
    expect(request).not.toHaveBeenCalled();
  });
});
