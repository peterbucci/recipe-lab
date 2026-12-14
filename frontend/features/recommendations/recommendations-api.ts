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

const LIMIT = 4;
const ERROR_CONTRACT = {
  fallbackCode: "member_recommendations_api_error",
  knownCodes: new Set([
    "account_setup_required",
    "authentication_required",
    "rate_limit_exceeded",
    "validation_error",
  ]),
};

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function parseResponse(
  value: unknown,
  parseCard: RecipeCardParser,
): MemberRecommendationsResponse | null {
  if (
    !isRecord(value) ||
    value.version !== 1 ||
    value.strategy !== "baseline-v1" ||
    (value.mode !== "for_you" && value.mode !== "featured" && value.mode !== "disabled") ||
    !Array.isArray(value.items) ||
    value.items.length > LIMIT ||
    (value.mode !== "for_you" && value.items.length > 0)
  ) {
    return null;
  }

  const items: MemberRecommendationItem[] = [];
  for (const item of value.items) {
    if (!isRecord(item)) return null;
    const reason = item.reason_code;
    if (
      reason !== "similar_saved" &&
      reason !== "similar_rated" &&
      reason !== "similar_adapted" &&
      reason !== "similar_viewed"
    ) {
      return null;
    }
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
  return { version: 1, strategy: "baseline-v1", mode: value.mode, items };
}

export async function fetchMyRecommendations(
  parseCard: RecipeCardParser,
  signal: AbortSignal,
): Promise<MemberRecommendationsResponse> {
  try {
    const response = await browserApiRequest(`/api/my/recommendations?limit=${LIMIT}`, {
      kind: "query",
      errorContract: ERROR_CONTRACT,
      retry: "never",
      sessionExpiry: "local",
      signal,
      timeoutMs: 1_500,
    });
    const data = parseResponse(response.data, parseCard);
    if (!data) throw new Error("Invalid recipe recommendations response.");
    return data;
  } catch (error) {
    // A late 401 for a discarded request must not expire a newer session.
    if (!signal.aborted && error instanceof ApiTransportError && error.status === 401) {
      notifySessionExpired();
    }
    throw error;
  }
}
