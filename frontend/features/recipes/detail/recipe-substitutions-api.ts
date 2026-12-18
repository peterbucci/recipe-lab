"use client";

import { anonymousBrowserQuery } from "../../../shared/api/browser";
import { ApiTransportError } from "../../../shared/api/core";
import type { operations } from "../../../shared/api/generated/generated";
import {
  fromRecipeTransportError,
  RECIPE_ERROR_CONTRACT,
  RecipeApiError,
} from "../shared/recipe-api-error";

export type RecipeSubstitutionOptions =
  operations["recipe_substitutions_api_recipes__recipe_version_id__substitutions_get"]["responses"][200]["content"]["application/json"];
export type RecipeSubstitutionOption = RecipeSubstitutionOptions["options"][number];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isUuid(value: unknown): value is string {
  return typeof value === "string" &&
    /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i.test(value);
}

function isText(value: unknown, limit: number): value is string {
  return typeof value === "string" && value.length <= limit && value.trim().length > 0;
}

function invalidResponse(): never {
  throw new RecipeApiError(
    "Recipe Lab received invalid swap options.",
    502,
    "invalid_recipe_substitutions",
  );
}

function parseOptions(data: unknown, source: string): RecipeSubstitutionOptions {
  if (
    !isRecord(data) ||
    !isUuid(data.recipe_version_id) ||
    data.recipe_version_id.toLowerCase() !== source ||
    !Array.isArray(data.options) ||
    data.options.length > 2
  ) {
    invalidResponse();
  }

  const rows = new Set<string>();
  const options = data.options.map((item: unknown): RecipeSubstitutionOption => {
    if (!isRecord(item)) invalidResponse();
    const { recipe_ingredient_id, title, description, kind, target_version_id } = item;
    if (
      !isUuid(recipe_ingredient_id) ||
      rows.has(recipe_ingredient_id.toLowerCase()) ||
      !isText(title, 80) ||
      !isText(description, 320)
    ) {
      invalidResponse();
    }
    rows.add(recipe_ingredient_id.toLowerCase());

    const row = { recipe_ingredient_id, title, description };
    if (kind === "guidance" && target_version_id === null) {
      return { ...row, kind, target_version_id };
    }
    if (
      kind === "comparison" &&
      isUuid(target_version_id) &&
      target_version_id.toLowerCase() !== source
    ) {
      return { ...row, kind, target_version_id };
    }
    invalidResponse();
  });
  return { recipe_version_id: data.recipe_version_id, options };
}

export async function fetchRecipeSubstitutions(
  recipeVersionId: string,
  signal: AbortSignal,
): Promise<RecipeSubstitutionOptions> {
  if (!isUuid(recipeVersionId)) {
    throw new RecipeApiError("Invalid recipe version.", 422, "invalid_identifier");
  }
  try {
    const response = await anonymousBrowserQuery(
      `/api/recipes/${recipeVersionId}/substitutions`,
      { errorContract: RECIPE_ERROR_CONTRACT, signal },
    );
    return parseOptions(response.data, recipeVersionId.toLowerCase());
  } catch (error) {
    if (signal.aborted) throw new DOMException("The request was aborted.", "AbortError");
    if (error instanceof ApiTransportError) throw fromRecipeTransportError(error);
    throw error;
  }
}
