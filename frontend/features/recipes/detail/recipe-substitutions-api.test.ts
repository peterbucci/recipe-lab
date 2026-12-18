import { afterEach, describe, expect, it, vi } from "vitest";

import {
  fetchRecipeSubstitutions,
  type RecipeSubstitutionOption,
} from "./recipe-substitutions-api";

const version = "ba000000-0000-4000-8000-000000000001";
const comparison = {
  recipe_ingredient_id: "ca000000-0000-4000-8000-000000000001",
  kind: "comparison",
  title: "Walnuts to pecans",
  description: "See the change in another version.",
  target_version_id: "da000000-0000-4000-8000-000000000001",
} satisfies RecipeSubstitutionOption;
const guidance = {
  recipe_ingredient_id: "ca000000-0000-4000-8000-000000000002",
  kind: "guidance",
  title: "Ingredient note",
  description: "Check the recipe notes.",
  target_version_id: null,
} satisfies RecipeSubstitutionOption;

function request(options: unknown, recipeVersionId = version) {
  vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(
    Response.json({ recipe_version_id: recipeVersionId, options }),
  ));
  return fetchRecipeSubstitutions(version, new AbortController().signal);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("public recipe substitutions", () => {
  it("reads one exact edition anonymously and keeps only the reviewed option fields", async () => {
    await expect(request([{ ...comparison, extra: "ignored" }, guidance])).resolves.toEqual({
      recipe_version_id: version,
      options: [comparison, guidance],
    });
    expect(fetch).toHaveBeenCalledExactlyOnceWith(
      `/api/recipes/${version}/substitutions`,
      expect.objectContaining({
        credentials: "omit",
        cache: "no-store",
        method: "GET",
        redirect: "error",
      }),
    );
  });

  it("allows separate occurrences to link to the same comparison", async () => {
    const other = { ...comparison, recipe_ingredient_id: guidance.recipe_ingredient_id };
    await expect(request([comparison, other])).resolves.toMatchObject({
      options: [comparison, other],
    });
  });

  it("distinguishes a valid unsupported edition from a different edition", async () => {
    await expect(request([])).resolves.toEqual({ recipe_version_id: version, options: [] });
    await expect(request([], comparison.target_version_id)).rejects.toMatchObject({
      code: "invalid_recipe_substitutions",
    });
  });

  it.each([
    { name: "missing list", options: undefined },
    { name: "non-array list", options: {} },
    { name: "missing option", options: [null] },
    { name: "invalid row", options: [{ ...guidance, recipe_ingredient_id: "milk" }] },
    { name: "unknown kind", options: [{ ...comparison, kind: "apply" }] },
    { name: "empty title", options: [{ ...guidance, title: "  " }] },
    { name: "long title", options: [{ ...guidance, title: "a".repeat(81) }] },
    { name: "long description", options: [{ ...guidance, description: "a".repeat(321) }] },
    { name: "missing description", options: [{ ...comparison, description: undefined }] },
    { name: "unexpected target", options: [{ ...comparison, kind: "guidance" }] },
    { name: "missing target", options: [{ ...guidance, kind: "comparison" }] },
    { name: "self target", options: [{ ...comparison, target_version_id: version.toUpperCase() }] },
    { name: "invalid target", options: [{ ...comparison, target_version_id: "/recipes" }] },
    { name: "duplicate row", options: [
      comparison, { ...guidance, recipe_ingredient_id: comparison.recipe_ingredient_id.toUpperCase() },
    ] },
    { name: "excess rows", options: [
      comparison, guidance, { ...guidance, recipe_ingredient_id: "ca000000-0000-4000-8000-000000000003" },
    ] },
  ])("rejects the entire response for $name", async ({ options }) => {
    await expect(request(options)).rejects.toMatchObject({
      code: "invalid_recipe_substitutions",
      status: 502,
    });
  });

  it("never dispatches an invalid version or an already cancelled read", async () => {
    vi.stubGlobal("fetch", vi.fn());
    const controller = new AbortController();
    await expect(fetchRecipeSubstitutions("../other", controller.signal))
      .rejects.toMatchObject({ code: "invalid_identifier" });
    controller.abort();
    await expect(fetchRecipeSubstitutions(version, controller.signal))
      .rejects.toMatchObject({ name: "AbortError" });
    expect(fetch).not.toHaveBeenCalled();
  });

  it("aborts an in-flight request when the caller cancels", async () => {
    const controller = new AbortController();
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockImplementation((_, init) =>
      new Promise((_, reject) => {
        init?.signal?.addEventListener("abort", () => reject(init.signal?.reason));
      }),
    ));
    const pending = fetchRecipeSubstitutions(version, controller.signal);
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });

  it("does not retry a failed read or expose service details", async () => {
    vi.stubGlobal("fetch", vi.fn<typeof fetch>().mockResolvedValue(
      Response.json({ error: { code: "internal", message: "private" } }, { status: 503 }),
    ));
    await expect(fetchRecipeSubstitutions(version, new AbortController().signal))
      .rejects.toMatchObject({ code: "recipe_api_error", status: 503, message: expect.not.stringContaining("private") });
    expect(fetch).toHaveBeenCalledOnce();
  });
});
