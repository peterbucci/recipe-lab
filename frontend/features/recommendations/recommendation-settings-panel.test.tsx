import { act, render, renderHook, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { CSRF_COOKIE_NAME } from "../../shared/api/browser-session";
import { RecommendationSettingsPanel } from "./recommendation-settings-panel";
import {
  acknowledgeDisplay,
  dismissRecommendation,
  exportRecommendationData,
  fetchRecommendationSettings,
  type RecommendationSettings,
  restoreRecommendation,
} from "./recommendations-api";
import { useRecommendationSettings } from "./use-recommendations";

const USER = "10000000-0000-4000-8000-000000000001";
const RECIPE = "20000000-0000-4000-8000-000000000002";
const VERSION = "30000000-0000-4000-8000-000000000003";
const BASE = "/api/my/recommendations";
const OFF: RecommendationSettings = {
  revision: "a".repeat(64),
  personalized: false, contribute: false, track_displays: false, collection_enabled: true,
  featured_receipt: null, featured_version_ids: [], hidden: [],
};
const PERSONALIZED = {
  ...OFF, revision: "b".repeat(64), personalized: true,
};
const ON = {
  ...PERSONALIZED, revision: "c".repeat(64), track_displays: true,
  featured_receipt: "receipt", featured_version_ids: [VERSION],
};
const PAGE = {
  page: 1, has_more: true, personalized: true, contribute: false, track_displays: true,
  contribution_since: null, updated_at: null, exposures: [], dismissals: [],
};
const fetchMock = vi.fn<typeof fetch>();

function Fixture({ initial = OFF }: { initial?: RecommendationSettings }) {
  const [settings, setSettings] = useState(initial);
  const [show, setShow] = useState(false);
  return (
    <>
      <button onClick={() => setShow(true)}>Open settings</button>
      {show && (
        <RecommendationSettingsPanel
          settings={settings}
          onChange={setSettings}
          onClose={() => setShow(false)}
        />
      )}
    </>
  );
}

beforeEach(() => {
  fetchMock.mockReset();
  vi.stubGlobal("fetch", fetchMock);
  document.cookie = `${CSRF_COOKIE_NAME}=test-token; Path=/`;
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  document.cookie = `${CSRF_COOKIE_NAME}=; Max-Age=0; Path=/`;
});

describe("recommendation controls", () => {
  it("allows personalization or contribution alone and restores focus after saving", async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(Response.json(PERSONALIZED))
      .mockResolvedValueOnce(Response.json({ ...OFF, contribute: true }));
    render(<Fixture />);
    const open = screen.getByRole("button", { name: "Open settings" });
    await user.click(open);
    expect(screen.getByRole("dialog", { name: "For you settings" })).toBeVisible();
    const personalize = screen.getByRole("checkbox", { name: "Personalize recipe suggestions" });
    const track = screen.getByRole("checkbox", { name: "Track recipe displays" });
    const share = screen.getByRole("checkbox", { name: "Help improve suggestions for everyone" });
    expect(personalize).toHaveFocus();
    expect(personalize).not.toBeChecked();
    expect(track).not.toBeChecked();
    expect(track).toBeDisabled();
    expect(share).not.toBeChecked();
    await user.keyboard(" ");
    expect(personalize).toBeChecked();
    expect(track).toBeEnabled();
    expect(track).not.toBeChecked();
    expect(track).toHaveAccessibleDescription(/30 days/);
    expect(share).not.toBeChecked();
    await user.keyboard("{Tab}{Tab}{Tab}{Enter}");
    expect(open).toHaveFocus();
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/settings`, expect.objectContaining({
      method: "PUT",
      credentials: "same-origin",
      body: JSON.stringify({ personalized: true, contribute: false, track_displays: false }),
    }));
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get("X-CSRF-Token")).toBe("test-token");
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get("If-Match")).toBe(`"${OFF.revision}"`);
    await user.click(open);
    expect(screen.getByRole("checkbox", { name: /Personalize/ })).toBeChecked();
    await user.keyboard(" {Tab} {Tab}{Enter}");
    expect(fetchMock.mock.calls[1][1]?.body)
      .toBe(JSON.stringify({ personalized: false, contribute: true, track_displays: false }));
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get("If-Match")).toBe(`"${PERSONALIZED.revision}"`);
    await user.click(open);
    expect(screen.getByRole("checkbox", { name: /Help improve/ })).toBeChecked();
    await user.keyboard("{Escape}");
    expect(open).toHaveFocus();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("saves a tracking-only change and never restores consent by toggling personalization", async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(Response.json(ON))
      .mockResolvedValueOnce(Response.json(PERSONALIZED));
    render(<Fixture initial={PERSONALIZED} />);
    const open = screen.getByText("Open settings");
    await user.click(open);
    await user.click(screen.getByRole("checkbox", { name: "Track recipe displays" }));
    expect(fetchMock).not.toHaveBeenCalled();
    await user.click(screen.getByText("Save changes"));
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      personalized: true, contribute: false, track_displays: true,
    });

    await user.click(open);
    const track = screen.getByRole("checkbox", { name: "Track recipe displays" });
    const personalize = screen.getByRole("checkbox", { name: /Personalize/ });
    expect(track).toBeChecked();
    await user.click(personalize);
    expect(track).not.toBeChecked();
    expect(track).toBeDisabled();
    await user.click(personalize);
    expect(track).not.toBeChecked();
    await user.click(screen.getByText("Save changes"));
    expect(JSON.parse(String(fetchMock.mock.calls[1][1]?.body))).toEqual({
      personalized: true, contribute: false, track_displays: false,
    });
  });

  it("allows a member to revoke tracking when the operator has paused collection", async () => {
    const user = userEvent.setup();
    const paused = { ...PERSONALIZED, collection_enabled: false };
    fetchMock.mockResolvedValueOnce(Response.json(paused));
    render(<Fixture initial={{ ...paused, track_displays: true }} />);
    await user.click(screen.getByText("Open settings"));
    const track = screen.getByRole("checkbox", { name: "Track recipe displays" });
    expect(track).toBeChecked();
    expect(track).toBeEnabled();
    await user.click(track);
    await user.click(screen.getByText("Save changes"));
    expect(JSON.parse(String(fetchMock.mock.calls[0][1]?.body))).toEqual({
      personalized: true, contribute: false, track_displays: false,
    });
  });

  it("keeps unsaved choices on failure, and discards them on Escape", async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 503 }));
    render(<Fixture initial={{ ...OFF, collection_enabled: false }} />);
    const open = screen.getByText("Open settings");
    await user.click(open);
    expect(screen.getByText(/Display tracking is unavailable/)).toBeVisible();
    const checkbox = screen.getByRole("checkbox", { name: /Personalize/ });
    await user.click(checkbox);
    expect(screen.getByRole("checkbox", { name: "Track recipe displays" })).toBeDisabled();
    await user.click(screen.getByText("Save changes"));
    expect(await screen.findByRole("alert")).toHaveTextContent(/try again/i);
    expect(checkbox).toBeChecked();
    await user.keyboard("{Escape}");
    await user.click(open);
    expect(screen.getByRole("checkbox", { name: /Personalize/ })).not.toBeChecked();
  });

  it("restores a withdrawn recipe independently while all choices remain off", async () => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    render(<Fixture initial={{ ...OFF, hidden: [
      { recipe_id: RECIPE, title: null }, { recipe_id: VERSION, title: "Rice" },
    ] }} />);
    await user.click(screen.getByText("Open settings"));
    await user.click(screen.getByText("Hidden recipes (2)"));
    await user.click(screen.getByRole("button", { name: "Restore Unavailable recipe 1" }));
    expect(fetchMock).toHaveBeenCalledWith(`${BASE}/dismissals/${RECIPE}`,
      expect.objectContaining({ method: "DELETE", body: undefined }));
    expect(new Headers(fetchMock.mock.calls[0][1]?.headers).get("If-Match")).toBe(`"${OFF.revision}"`);
    expect(screen.getByText("Hidden recipes (1)")).toHaveFocus();
    expect(screen.getByText("Rice")).toBeVisible();
    expect(screen.queryByText("Unavailable recipe 1")).toBeNull();
    expect(screen.getByRole("checkbox", { name: /Personalize/ })).not.toBeChecked();
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it.each(["save", "restore"])("blocks stale %s and asks for a reload", async (action) => {
    const user = userEvent.setup();
    fetchMock.mockResolvedValueOnce(Response.json({
      error: { code: "stale_recommendation_settings" },
    }, { status: 412 }));
    render(<Fixture initial={{ ...OFF, hidden: [{ recipe_id: RECIPE, title: "Rice" }] }} />);
    await user.click(screen.getByText("Open settings"));
    await user.click(screen.getByRole("checkbox", { name: /Personalize/ }));
    await user.click(screen.getByText("Hidden recipes (1)"));
    const submit = screen.getByText("Save changes");
    const restore = screen.getByRole("button", { name: "Restore Rice" });
    await user.click(action === "save" ? submit : restore);
    expect(await screen.findByRole("alert")).toHaveTextContent(/reload this page/i);
    expect(screen.getByText("Rice")).toBeVisible();
    await user.click(restore);
    await user.click(submit);
    expect(fetchMock).toHaveBeenCalledOnce();
  });

  it("rejects a stale local update after a newer settings revision", async () => {
    fetchMock.mockResolvedValueOnce(Response.json(OFF));
    const { result } = renderHook(() => useRecommendationSettings(USER));
    await waitFor(() => expect(result.current.data).toEqual(OFF));
    const before = result.current.setSettings;
    act(() => before(ON));
    act(() => before(OFF));
    expect(result.current.data).toEqual(ON);
  });

  it("discards old reads and setting mutations when the account changes and returns", async () => {
    const delayed = Promise.withResolvers<Response>();
    fetchMock.mockReturnValueOnce(delayed.promise)
      .mockResolvedValueOnce(Response.json(OFF))
      .mockResolvedValueOnce(Response.json(OFF));
    const { result, rerender } = renderHook((id: string | null) => useRecommendationSettings(id), {
      initialProps: null as string | null,
    });
    expect(fetchMock).not.toHaveBeenCalled();
    rerender("first");
    const previous = result.current.setSettings;
    rerender("second");
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await waitFor(() => expect(result.current.data).toEqual(OFF));
    rerender("first");
    expect(result.current.data).toBeNull();
    await waitFor(() => expect(result.current.data).toEqual(OFF));
    await act(async () => {
      delayed.resolve(Response.json(ON));
      previous(ON);
    });
    expect(result.current.data).toEqual(OFF);
  });

  it("distinguishes server rollback from an ordinary settings error", async () => {
    fetchMock.mockResolvedValueOnce(Response.json({
      error: { code: "recommendation_pilot_disabled" },
    }, { status: 403 })).mockResolvedValueOnce(new Response(null, { status: 503 }));
    const { result } = renderHook(() => useRecommendationSettings(USER));
    await waitFor(() => expect(result.current.phase).toBe("disabled"));
    act(() => result.current.retry());
    await waitFor(() => expect(result.current.phase).toBe("error"));
  });

  it.each([
    { revision: undefined }, { revision: "a".repeat(63) }, { revision: "A".repeat(64) },
    { personalized: "yes" }, { contribute: null }, { collection_enabled: 1 },
    { track_displays: undefined }, { track_displays: 1 }, { track_displays: false },
    { personalized: false, featured_receipt: null, featured_version_ids: [] },
    { featured_receipt: "bad token" }, { featured_version_ids: [VERSION, VERSION] },
    { personalized: false }, { collection_enabled: false }, { featured_version_ids: [] },
    { hidden: [{ recipe_id: "../invalid", title: "Private" }] },
  ])("rejects an inconsistent settings response %#", async (invalid) => {
    fetchMock.mockResolvedValueOnce(Response.json({ ...ON, ...invalid }));
    await expect(fetchRecommendationSettings(new AbortController().signal)).rejects.toThrow();
  });

  it("sends only bounded display fields to protected endpoints and requires exact success", async () => {
    const display = { receipt: "receipt", position: 1, recipe_version_id: VERSION, private: USER };
    const signal = new AbortController().signal;
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response(null, { status: 204 }))
      .mockResolvedValueOnce(new Response(null, { status: 200 }));
    await acknowledgeDisplay(display, signal);
    await dismissRecommendation(display, signal, "taste");
    for (const [index, path] of ["displays", "dismissals"].entries()) {
      const [url, options] = fetchMock.mock.calls[index];
      expect(url).toBe(`${BASE}/${path}`);
      expect(options?.method).toBe("POST");
      expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe("test-token");
      expect(new Headers(options?.headers).has("If-Match")).toBe(false);
      expect(JSON.parse(String(options?.body))).toEqual({
        receipt: "receipt", position: 1, recipe_version_id: VERSION,
        ...(index === 1 ? { reason: "taste" } : {}),
      });
    }
    await expect(acknowledgeDisplay(display, signal)).rejects.toThrow();
    await expect(restoreRecommendation("../other", ON.revision, signal)).rejects.toThrow();
    await expect(restoreRecommendation(RECIPE, "*", signal)).rejects.toThrow();
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });
});

describe("recommendation data export", () => {
  it("assembles only declared fields from this member’s pages", async () => {
    const entry = {
      recipe_version_id: VERSION, displayed_at: "2026-10-12T12:00:00Z", undone_at: null,
      strategy: "featured-v1", artifact_version: "featured-v1", policy: "local-v1",
      position: 2, contribute: false,
    };
    const hidden = {
      recipe_id: RECIPE, recipe_version_id: VERSION, reason: "taste",
      dismissed_at: "2026-10-12T12:30:00Z",
    };
    fetchMock.mockResolvedValueOnce(Response.json({
      ...PAGE, exposures: [{ ...entry, receipt: "private" }], private: "secret",
    })).mockResolvedValueOnce(Response.json({
      ...PAGE, dismissals: [hidden], page: 2, has_more: false, user_id: USER, revision: ON.revision,
    }));
    const data = await exportRecommendationData(ON.revision, new AbortController().signal);
    expect(data).toEqual({
      personalized: true, contribute: false, track_displays: true,
      updated_at: null, contribution_since: null,
      exposures: [entry], dismissals: [hidden],
    });
    expect(fetchMock.mock.calls.map(([url]) => url))
      .toEqual([`${BASE}/export?page=1`, `${BASE}/export?page=2`]);
    for (const [, options] of fetchMock.mock.calls) {
      expect(options?.method).toBe("GET");
      expect(new Headers(options?.headers).get("If-Match")).toBe(`"${ON.revision}"`);
    }
  });

  it.each([
    { page: 1 }, { updated_at: "2026-11-09T00:00:00Z" },
    { track_displays: undefined }, { track_displays: "true" }, { track_displays: false },
  ])(
    "discards all pages on inconsistent pagination, update time or consent %#", async (delta) => {
      fetchMock.mockResolvedValueOnce(Response.json(PAGE))
        .mockResolvedValueOnce(Response.json({ ...PAGE, page: 2, has_more: false, ...delta }));
      await expect(exportRecommendationData(ON.revision, new AbortController().signal)).rejects.toThrow();
    },
  );

  it("stops without a partial download if the session or choices change before page two", async () => {
    const user = userEvent.setup();
    const download = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    fetchMock.mockResolvedValueOnce(Response.json(PAGE))
      .mockResolvedValueOnce(Response.json({
        error: { code: "stale_recommendation_settings" },
      }, { status: 412 }));
    render(<Fixture initial={ON} />);
    await user.click(screen.getByText("Open settings"));
    const button = screen.getByText("Download my data");
    await user.click(button);
    expect(await screen.findByRole("alert")).toHaveTextContent(/reload this page/i);
    expect(button).toHaveAttribute("aria-disabled", "true");
    await user.click(button);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(new Headers(fetchMock.mock.calls[1][1]?.headers).get("If-Match")).toBe(`"${ON.revision}"`);
    expect(download).not.toHaveBeenCalled();
  });

  it("cancels unfinished downloads on close", async () => {
    const user = userEvent.setup();
    const delayed = Promise.withResolvers<Response>();
    fetchMock.mockReturnValueOnce(delayed.promise);
    render(<Fixture />);
    await user.click(screen.getByText("Open settings"));
    await user.click(screen.getByText("Download my data"));
    await user.keyboard("{Escape}");
    expect(fetchMock.mock.calls[0][1]?.signal?.aborted).toBe(true);
    await act(async () => delayed.resolve(Response.json(PAGE)));
    expect(fetchMock).toHaveBeenCalledOnce();
  });
});
