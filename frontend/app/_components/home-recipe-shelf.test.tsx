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

function response(mode: "disabled" | "featured" | "for_you" = "for_you", title = pasta.title) {
  return Response.json({
    version: 1,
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

function renderShelf(initialSession: AuthSession = member, enabled = true) {
  render(
    <AuthSessionProvider initialSession={initialSession}>
      <HomeRecipeShelf enabled={enabled} featured={featured} />
      <SessionControls />
    </AuthSessionProvider>,
  );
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
  vi.stubGlobal("fetch", request);
});

afterEach(() => {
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
    expect(request).not.toHaveBeenCalled();
  });

  it.each([
    [member, false],
    [{ status: "anonymous" }, true],
    [{ status: "onboarding_required", user: alice }, true],
    [{ ...member, temporary: true }, true],
  ] satisfies [AuthSession, boolean][])("keeps discovery public for %o with enabled=%s", async (session, enabled) => {
    await act(async () => renderShelf(session, enabled));
    expectFeatured();
    expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    expect(request).not.toHaveBeenCalled();
  });

  it("keeps one grid, announces loading, and exposes a keyboard-accessible reason and exact edition", async () => {
    const user = userEvent.setup();
    const pending = Promise.withResolvers<Response>();
    request.mockReturnValueOnce(pending.promise);
    renderShelf();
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

  it("keeps the explanation visible when the pointer moves from the icon to the tip", async () => {
    const user = userEvent.setup();
    request.mockResolvedValueOnce(response());
    renderShelf();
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
    renderShelf();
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
    renderShelf();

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
    renderShelf();
    fireEvent.click(forYou());
    await act(async () => vi.advanceTimersByTimeAsync(1_500));
    expect(screen.getByText(/couldn't load suggestions/)).toBeVisible();
    expectFeatured();
    expect(screen.getByRole("button", { name: "Featured", pressed: true })).toBeVisible();
  });

  it("removes the optional switch on rollback and preserves keyboard focus", async () => {
    request.mockResolvedValueOnce(response("disabled"));
    renderShelf();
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
    renderShelf();
    fireEvent.click(forYou());
    fireEvent.click(screen.getByText("Switch accounts"));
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
    renderShelf();
    fireEvent.click(forYou());
    expect(await screen.findByText("Garlic Pasta")).toBeVisible();
    if (change === "expiry") {
      act(() => { window.dispatchEvent(new Event(AUTH_SESSION_EXPIRED_EVENT)); });
    } else {
      fireEvent.click(screen.getByText(change === "switch" ? "Switch accounts" : "Sign out"));
    }
    expectFeatured();
    if (change !== "switch") {
      expect(screen.queryByRole("button", { name: "For you" })).not.toBeInTheDocument();
    }
    expect(request).toHaveBeenCalledTimes(1);
  });

  it("clears a suspended tab and checks its session on resume before offering For you", async () => {
    request.mockResolvedValueOnce(response()).mockResolvedValueOnce(Response.json(otherMember));
    renderShelf();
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
