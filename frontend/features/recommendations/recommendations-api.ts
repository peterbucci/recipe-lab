"use client";

import { browserApiRequest } from "../../shared/api/browser";
import { notifySessionExpired } from "../../shared/api/browser-session";
import { ApiTransportError } from "../../shared/api/core";
import type { operations } from "../../shared/api/generated/generated";

type RecommendationsOperation =
  operations["my_recommendations_api_my_recommendations_get"];
export type MemberRecommendationsResponse =
  RecommendationsOperation["responses"][200]["content"]["application/json"];
export type MemberRecommendationItem = MemberRecommendationsResponse["items"][number];
export type RecipeCardParser = (value: unknown) => MemberRecommendationItem["recipe"] | null;

type SettingsQuery = operations["get_recommendation_settings_api_my_recommendations_settings_get"];
type SettingsUpdate = operations["update_recommendation_settings_api_my_recommendations_settings_put"];
type Display = operations["acknowledge_display_api_my_recommendations_displays_post"];
type Dismissal = operations["dismiss_recommendation_api_my_recommendations_dismissals_post"];
type ExportQuery = operations["export_recommendations_api_my_recommendations_export_get"];
export type RecommendationSettings =
  SettingsQuery["responses"][200]["content"]["application/json"];
export type RecommendationDisplay = Display["requestBody"]["content"]["application/json"];
type Choices = SettingsUpdate["requestBody"]["content"]["application/json"];
type Feedback = Dismissal["requestBody"]["content"]["application/json"];
type ExportPage = ExportQuery["responses"][200]["content"]["application/json"];

const LIMIT = 4;
const ROOT = "/api/my/recommendations";
const ERROR_CONTRACT = {
  fallbackCode: "member_recommendations_api_error",
  knownCodes: new Set([
    "account_setup_required",
    "authentication_required",
    "invalid_csrf",
    "invalid_recommendation_display",
    "recommendation_pilot_disabled",
    "stale_recommendation_settings",
    "rate_limit_exceeded",
    "validation_error",
  ]),
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

function isReceipt(value: unknown): value is string | null {
  return value === null ||
    (typeof value === "string" && value.length <= 2048 && /^\S+$/.test(value));
}

function isRevision(value: unknown): value is string {
  return typeof value === "string" && /^[0-9a-f]{64}$/.test(value);
}

function isReason(
  reason: unknown,
  strategy: MemberRecommendationsResponse["strategy"],
): reason is MemberRecommendationItem["reason_code"] {
  return reason === "similar_saved" || reason === "similar_rated" ||
    reason === "similar_adapted" || reason === "similar_viewed" ||
    (strategy === "content-v2" && (
      reason === "similar_method" || reason === "similar_category" || reason === "related_recipe"
    ));
}

function parseResponse(
  value: unknown,
  parseCard: RecipeCardParser,
): MemberRecommendationsResponse | null {
  if (
    !isRecord(value) ||
    value.version !== 1 ||
    (value.strategy !== "baseline-v1" && value.strategy !== "content-v2") ||
    (value.mode !== "for_you" && value.mode !== "featured" && value.mode !== "disabled") ||
    !Array.isArray(value.items) ||
    value.items.length > LIMIT ||
    !isReceipt(value.receipt) ||
    (value.mode !== "for_you" && (value.items.length > 0 || value.receipt !== null)) ||
    (value.items.length === 0 && value.receipt !== null)
  ) {
    return null;
  }

  const items: MemberRecommendationItem[] = [];
  for (const item of value.items) {
    if (!isRecord(item)) return null;
    const reason = item.reason_code;
    if (!isReason(reason, value.strategy)) return null;
    const recipe = parseCard(item.recipe);
    if (
      !recipe?.is_current ||
      (recipe.current_version && recipe.current_version.id !== recipe.id) ||
      items.some((prior) =>
        prior.recipe.id === recipe.id || prior.recipe.recipe_id === recipe.recipe_id
      )
    ) {
      return null;
    }
    items.push({ recipe, reason_code: reason });
  }
  return { version: 1, strategy: value.strategy, mode: value.mode, items, receipt: value.receipt };
}

async function request(
  path: string,
  signal: AbortSignal,
  options?:
    | { method: "GET"; revision: string }
    | { method: "PUT"; body: Choices; revision: string }
    | { method: "POST"; body: Feedback | RecommendationDisplay }
    | { method: "DELETE"; revision: string },
) {
  signal.throwIfAborted();
  const write = options?.method === "GET" ? undefined : options;
  const common = { signal, sessionExpiry: "local", errorContract: ERROR_CONTRACT } as const;
  const empty = write && write.method !== "PUT";
  const headers = new Headers();
  if (write && write.method !== "DELETE") headers.set("Content-Type", "application/json");
  if (options && options.method !== "POST") {
    if (!isRevision(options.revision)) throw new Error("Invalid settings revision.");
    headers.set("If-Match", `"${options.revision}"`);
  }
  try {
    const response = await browserApiRequest(ROOT + path, write ? {
      ...common,
      kind: "mutation",
      method: write.method,
      csrf: "member",
      identity: null,
      headers,
      body: write.method === "DELETE" ? undefined : JSON.stringify(write.body),
      responseBody: empty ? "empty" : "json",
    } : {
      ...common, kind: "query", headers, retry: "never", timeoutMs: 1_500,
    });
    signal.throwIfAborted();
    if (response.status !== (empty ? 204 : 200)) throw new Error("Invalid recommendation response.");
    return response.data;
  } catch (error) {
    // A late 401 for a discarded request must not expire a newer session.
    if (!signal.aborted && error instanceof ApiTransportError && error.status === 401 &&
        error.reason !== "not_sent") {
      notifySessionExpired();
    }
    throw error;
  }
}

export async function fetchMyRecommendations(
  parseCard: RecipeCardParser,
  signal: AbortSignal,
): Promise<MemberRecommendationsResponse> {
  const data = parseResponse(await request(`?limit=${LIMIT}`, signal), parseCard);
  if (!data) throw new Error("Invalid recipe recommendations response.");
  return data;
}

function parseSettings(value: unknown): RecommendationSettings {
  if (
    !isRecord(value) ||
    !isRevision(value.revision) ||
    typeof value.personalized !== "boolean" ||
    typeof value.contribute !== "boolean" ||
    typeof value.track_displays !== "boolean" ||
    (value.track_displays && !value.personalized) ||
    typeof value.collection_enabled !== "boolean" ||
    !Array.isArray(value.hidden) ||
    !isReceipt(value.featured_receipt) ||
    !Array.isArray(value.featured_version_ids) ||
    value.featured_version_ids.length > LIMIT ||
    !value.featured_version_ids.every(isUuid) ||
    new Set(value.featured_version_ids).size !== value.featured_version_ids.length ||
    (value.featured_receipt === null) !== (value.featured_version_ids.length === 0) ||
    (value.featured_receipt && (!value.track_displays || !value.collection_enabled))
  ) {
    throw new Error("Invalid recommendation settings.");
  }
  const seen = new Set<string>();
  const hidden = value.hidden.map((item: unknown) => {
    if (!isRecord(item) || !isUuid(item.recipe_id) || seen.has(item.recipe_id) ||
        (item.title !== null && (typeof item.title !== "string" ||
          !item.title.trim() || item.title.length > 500))) {
      throw new Error("Invalid hidden recipe.");
    }
    seen.add(item.recipe_id);
    return { recipe_id: item.recipe_id, title: item.title };
  });
  return {
    revision: value.revision,
    personalized: value.personalized,
    contribute: value.contribute,
    track_displays: value.track_displays,
    collection_enabled: value.collection_enabled,
    featured_receipt: value.featured_receipt,
    featured_version_ids: value.featured_version_ids,
    hidden,
  };
}

export async function fetchRecommendationSettings(signal: AbortSignal) {
  return parseSettings(await request("/settings", signal));
}

export async function updateRecommendationSettings(
  { personalized, contribute, track_displays }: Choices,
  revision: string,
  signal: AbortSignal,
) {
  return parseSettings(await request("/settings", signal, {
    method: "PUT", revision, body: { personalized, contribute, track_displays },
  }));
}

export async function acknowledgeDisplay(
  { receipt, position, recipe_version_id }: RecommendationDisplay,
  signal: AbortSignal,
) {
  await request("/displays", signal, {
    method: "POST", body: { receipt, position, recipe_version_id },
  });
}

export async function dismissRecommendation(
  { receipt, position, recipe_version_id }: Omit<Feedback, "reason">,
  signal: AbortSignal,
  reason?: Feedback["reason"],
) {
  await request("/dismissals", signal, {
    method: "POST", body: { receipt, position, recipe_version_id, reason },
  });
}

export async function restoreRecommendation(recipeId: string, revision: string, signal: AbortSignal) {
  if (!isUuid(recipeId)) throw new Error("Invalid recipe ID.");
  await request(`/dismissals/${recipeId}`, signal, { method: "DELETE", revision });
}

function timestamp(value: unknown): value is string {
  return typeof value === "string" && Number.isFinite(Date.parse(value));
}

// Project only export fields. Never copy a response envelope, receipt or secret
// into the file, even if the API later adds more fields.
function exposure(value: unknown): ExportPage["exposures"][number] {
  if (isRecord(value)) {
    const { position, strategy, artifact_version, policy, recipe_version_id,
      contribute, displayed_at, undone_at } = value;
    if (typeof position === "number" && Number.isInteger(position) && position >= 0 &&
        position < LIMIT && typeof strategy === "string" && typeof artifact_version === "string" &&
        typeof policy === "string" && isUuid(recipe_version_id) && typeof contribute === "boolean" &&
        timestamp(displayed_at) && (undone_at === null || timestamp(undone_at))) {
      return { position, strategy, artifact_version, policy, recipe_version_id,
        contribute, displayed_at, undone_at };
    }
  }
  throw new Error("Invalid recommendation display.");
}

function dismissal(value: unknown): ExportPage["dismissals"][number] {
  if (isRecord(value)) {
    const { recipe_id, recipe_version_id, reason, dismissed_at } = value;
    if (isUuid(recipe_id) && isUuid(recipe_version_id) && timestamp(dismissed_at) &&
        (reason === null || reason === "taste" || reason === "seen" || reason === "diet")) {
      return { recipe_id, recipe_version_id, reason, dismissed_at };
    }
  }
  throw new Error("Invalid recommendation dismissal.");
}

export async function exportRecommendationData(revision: string, signal: AbortSignal) {
  const exposures: ExportPage["exposures"][number][] = [];
  const dismissals: ExportPage["dismissals"][number][] = [];
  let choices: Omit<ExportPage, "exposures" | "dismissals" | "page" | "has_more"> | undefined;
  // An invalid cursor must not trigger unbounded downloads or silently truncate data.
  for (let page = 1; page <= 100; page++) {
    const data = await request(`/export?page=${page}`, signal, { method: "GET", revision });
    if (
      !isRecord(data) || data.page !== page ||
      typeof data.has_more !== "boolean" || typeof data.personalized !== "boolean" ||
      typeof data.contribute !== "boolean" ||
      typeof data.track_displays !== "boolean" || (data.track_displays && !data.personalized) ||
      (data.updated_at !== null && !timestamp(data.updated_at)) ||
      (data.contribution_since !== null && !timestamp(data.contribution_since)) ||
      (choices && (choices.updated_at !== data.updated_at ||
        choices.personalized !== data.personalized || choices.track_displays !== data.track_displays ||
        choices.contribute !== data.contribute || choices.contribution_since !== data.contribution_since)) ||
      !Array.isArray(data.exposures) || data.exposures.length > 100 ||
      !Array.isArray(data.dismissals) || data.dismissals.length > 100
    ) {
      throw new Error("Inconsistent recommendation export.");
    }
    choices ??= {
      personalized: data.personalized, contribute: data.contribute, track_displays: data.track_displays,
      updated_at: data.updated_at, contribution_since: data.contribution_since,
    };
    exposures.push(...data.exposures.map(exposure));
    dismissals.push(...data.dismissals.map(dismissal));
    if (!data.has_more) return { ...choices, exposures, dismissals };
  }
  throw new Error("Recommendation export exceeded the download limit.");
}
