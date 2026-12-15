import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AUTH_SESSION_EXPIRED_EVENT } from "../../shared/api/browser-session";
import {
  fetchMyRecommendations,
  type MemberRecommendationItem,
} from "./recommendations-api";
import { useRecommendations } from "./use-recommendations";

const CARD: MemberRecommendationItem["recipe"] = {
  id: "edition",
  recipe_id: "stable",
  lineage_id: "lineage",
  author: { display_name: "Alice Cook", handle: "alice", id: "cook" },
  adaptation_source: null,
  average_rating: null,
  categories: [],
  created_at: "2026-08-20T00:00:00Z",
  current_version: null,
  declared_change_reason: null,
  description: null,
  edition_number: 1,
  is_current: true,
  parent: null,
  parent_version_id: null,
  previous_version_id: null,
  published_at: "2026-08-21T00:00:00Z",
  rating_count: 0,
  relation_kind: "original",
  save_count: 0,
  servings: "4",
  title: "Pasta",
  version_number: 1,
};

// App composition supplies the recipe feature's full parser.
function parseCard(value: unknown) {
  if (typeof value === "number") {
    return { ...CARD, id: `edition-${value}`, recipe_id: `stable-${value}` };
  }
  if (value === "older") return { ...CARD, is_current: false };
  if (value === "newer") return { ...CARD, id: "another-edition" };
  if (value === "conflict") {
    return { ...CARD, current_version: { ...CARD, id: "different" } };
  }
  return value === "pasta" ? CARD : null;
}

const ITEM = { recipe: "pasta", reason_code: "similar_saved" };
const MATCH = {
  version: 1, mode: "for_you", strategy: "baseline-v1", items: [ITEM], receipt: null,
};
const EMPTY = { ...MATCH, mode: "featured", items: [] };
const FULL_SHELF = [
  "similar_saved",
  "similar_rated",
  "similar_adapted",
  "similar_viewed",
].map((reason_code, recipe) => ({ recipe, reason_code }));

function renderShelf(initialUser: string | null) {
  return renderHook(
    ({ userId }: { userId: string | null }) => useRecommendations(userId, parseCard),
    { initialProps: { userId: initialUser } },
  );
}

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("member recommendation reads", () => {
  it("only sends the limit and returns validated cards and reasons", async () => {
    const fetchMock = vi.fn<typeof fetch>().mockResolvedValue(
      Response.json({ ...MATCH, history: "private", items: [{ ...ITEM, score: 0.8 }] }),
    );
    vi.stubGlobal("fetch", fetchMock);
    const { result, rerender } = renderShelf(null);
    expect(result.current).toMatchObject({ phase: "idle", data: null });
    expect(fetchMock).not.toHaveBeenCalled();

    rerender({ userId: "private-member-id" });
    expect(result.current).toMatchObject({ phase: "loading", data: null });
    await waitFor(() => expect(result.current.phase).toBe("ready"));
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/my/recommendations?limit=4",
      expect.objectContaining({
        method: "GET",
        credentials: "same-origin",
        cache: "no-store",
        redirect: "error",
      }),
    );
    const headers = new Headers(fetchMock.mock.calls[0][1]?.headers);
    expect(Array.from(headers.entries())).toEqual([["accept", "application/json"]]);
    expect(result.current.data).toEqual({
      ...MATCH,
      items: [{ recipe: CARD, reason_code: ITEM.reason_code }],
    });
    rerender({ userId: null });
    expect(result.current).toMatchObject({ phase: "idle", data: null });
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("accepts four distinct results and preserves the order of the supported reasons", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(
      Response.json({ ...MATCH, items: FULL_SHELF }),
    ));
    const data = await fetchMyRecommendations(parseCard, new AbortController().signal);
    expect(data.items).toEqual(FULL_SHELF.map(({ recipe, reason_code }) => ({
      recipe: parseCard(recipe),
      reason_code,
    })));
  });

  it("keeps the strategy, receipt and ordered evidence when content-v2 serves a shelf", async () => {
    const items = ["similar_method", "similar_category", "related_recipe", "similar_saved"]
      .map((reason_code, recipe) => ({ recipe, reason_code }));
    const result = { ...MATCH, strategy: "content-v2", receipt: "signed-v2", items };
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(Response.json(result)));
    const data = await fetchMyRecommendations(parseCard, new AbortController().signal);
    expect(data).toEqual({
      ...result,
      items: items.map(({ recipe, reason_code }) => ({ recipe: parseCard(recipe), reason_code })),
    });
  });

  it.each([
    { version: 2 },
    { mode: "unknown" },
    { strategy: "learned" },
    { items: [{ ...ITEM, reason_code: "similar_method" }] },
    { items: [{ ...ITEM, reason_code: "similar_category" }] },
    { items: [{ ...ITEM, reason_code: "related_recipe" }] },
    { strategy: "content-v2", items: [{ ...ITEM, reason_code: "other_cooks_liked" }] },
    { strategy: "content-v2", items: [ITEM, { ...ITEM, recipe: "newer" }] },
    { mode: "disabled" },
    { mode: "featured" },
    { receipt: undefined },
    { receipt: " " },
    { receipt: "x".repeat(2049) },
    { receipt: 42 },
    { receipt: "token", items: [] },
    { receipt: "token", mode: "disabled", items: [] },
    { items: null },
    { items: [null] },
    { items: [{ ...ITEM, reason_code: "Because of your private history" }] },
    { items: [{ ...ITEM, recipe: null }] },
    { items: [{ ...ITEM, recipe: "older" }] },
    { items: [{ ...ITEM, recipe: "conflict" }] },
    { items: [ITEM, ITEM] },
    { items: [ITEM, { ...ITEM, recipe: "newer" }] },
    { items: [...FULL_SHELF, ITEM] },
  ])("rejects malformed or ineligible result %#", async (invalid) => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(Response.json({
      ...MATCH,
      ...invalid,
    })));
    await expect(fetchMyRecommendations(parseCard, new AbortController().signal))
      .rejects.toThrow("Invalid recipe recommendations response.");
  });

  it("discards a late success after an account changes, including a switch back", async () => {
    const first = Promise.withResolvers<Response>();
    const fetchMock = vi.fn<typeof fetch>()
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce(Response.json(MATCH))
      .mockResolvedValueOnce(Response.json(EMPTY));
    vi.stubGlobal("fetch", fetchMock);
    const { result, rerender } = renderShelf("a");
    rerender({ userId: "b" });
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await waitFor(() => expect(result.current.data?.mode).toBe("for_you"));
    rerender({ userId: "a" });
    expect(result.current).toMatchObject({ phase: "loading", data: null });
    await waitFor(() => expect(result.current.data).toEqual(EMPTY));
    await act(async () => first.resolve(Response.json(MATCH)));
    expect(result.current.data).toEqual(EMPTY);
  });

  it("cancels on retry and on unmount without expiring the active session", async () => {
    const expired = vi.fn();
    const stale = Promise.withResolvers<Response>();
    const current = Promise.withResolvers<Response>();
    const fetchMock = vi.fn<typeof fetch>()
      .mockReturnValueOnce(stale.promise)
      .mockResolvedValueOnce(new Response(null, { status: 401 }))
      .mockReturnValueOnce(current.promise);
    vi.stubGlobal("fetch", fetchMock);
    window.addEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
    try {
      const { result, unmount } = renderShelf("a");
      act(() => result.current.retry());
      expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
      await waitFor(() => expect(result.current.phase).toBe("error"));
      expect(expired).toHaveBeenCalledOnce();
      act(() => result.current.retry());
      expect(result.current).toMatchObject({ phase: "loading", data: null });
      await act(async () => stale.resolve(new Response(null, { status: 401 })));
      expect(expired).toHaveBeenCalledOnce();
      expect(result.current.phase).toBe("loading");
      unmount();
      expect(fetchMock.mock.calls[2][1]?.signal?.aborted).toBe(true);
      await act(async () => current.resolve(Response.json(MATCH)));
    } finally {
      window.removeEventListener(AUTH_SESSION_EXPIRED_EVENT, expired);
    }
  });

  it("times out once at 1.5 seconds and only retries on demand", async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn<typeof fetch>()
      .mockImplementationOnce((_input, init) => new Promise((_resolve, reject) => {
        init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      }))
      .mockResolvedValueOnce(Response.json({ ...EMPTY, mode: "disabled" }));
    vi.stubGlobal("fetch", fetchMock);
    const { result } = renderShelf("a");
    await act(async () => { await vi.advanceTimersByTimeAsync(1_499); });
    expect(result.current.phase).toBe("loading");
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(result.current).toMatchObject({ phase: "error", data: null });
    expect(fetchMock).toHaveBeenCalledOnce();
    await act(async () => result.current.retry());
    expect(result.current.data?.mode).toBe("disabled");
  });
});
