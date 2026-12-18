import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { AuthSession } from "../../auth/auth-api";
import type {
  RecipeDetail,
} from "../shared/recipe-contracts";
import type { RecipeHistory } from "../shared/recipe-history";
import type { RecipeInstructionAction } from "../shared/recipe-structure";
import { AuthSessionProvider } from "../../auth/auth-session-provider";
import { RecipeDetailView } from "./recipe-detail-view";

const mocks = vi.hoisted(() => ({
  fetchCookFollowState: vi.fn(),
  fetchRecipeSubstitutions: vi.fn(),
  fetchRecipeViewerState: vi.fn(),
  setCookFollowing: vi.fn(),
}));

vi.mock("./recipe-substitutions-api", () => ({
  fetchRecipeSubstitutions: mocks.fetchRecipeSubstitutions,
}));

vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: vi.fn() }),
}));

vi.mock("../shared/interaction-api", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("../shared/interaction-api")>();
  return { ...actual, fetchRecipeViewerState: mocks.fetchRecipeViewerState };
});

vi.mock("../../community/member-follow-api", async (importOriginal) => {
  const actual =
    await importOriginal<typeof import("../../community/member-follow-api")>();
  return {
    ...actual,
    fetchCookFollowState: mocks.fetchCookFollowState,
    setCookFollowing: mocks.setCookFollowing,
  };
});

vi.mock("./recipe-view-tracker", () => ({
  RecipeViewTracker: ({ recipeVersionId }: { recipeVersionId: string }) => (
    <span data-testid="view-tracker">{recipeVersionId}</span>
  ),
}));

const member: AuthSession = {
  status: "authenticated",
  user: { id: "member-one", display_name: "First Cook", handle: "first-cook" },
};

function detail(overrides: Partial<RecipeDetail> = {}): RecipeDetail {
  return {
    adaptation_source: null,
    current_version: null,
    declared_change_reason: null,
    edition_number: 1,
    id: "carrot-v2",
    is_current: true,
    lineage_id: "carrot-lineage",
    parent_version_id: "carrot-v1",
    previous_version_id: null,
    recipe_id: "carrot-recipe",
    relation_kind: "adaptation",
    version_number: 2,
    title: "Lower-Sugar Pecan Carrot Cake",
    description: "The original snack cake with less sugar and pecans.",
    servings: "8.00",
    categories: [
      { id: "category-one", name: "Baking", slug: "baking" },
      { id: "category-two", name: "Dessert", slug: "dessert" },
    ],
    created_at: "2026-08-20T00:00:00Z",
    published_at: "2026-08-21T00:00:00Z",
    author: {
      id: "cook-two",
      handle: "second-cook",
      display_name: "Second Cook",
    },
    average_rating: 4.5,
    rating_count: 2,
    save_count: 876,
    total_time_minutes: 85,
    active_time_minutes: 25,
    difficulty: "medium",
    notes: null,
    viewer_state: null,
    parent: {
      id: "carrot-v1",
      version_number: 1,
      title: "Carrot Walnut Snack Cake",
      author: {
        id: "cook-one",
        handle: "first-cook",
        display_name: "First Cook",
      },
    },
    children: [
      {
        id: "carrot-v3",
        version_number: 3,
        title: "Orange Raisin Carrot Cake",
        author: {
          id: "cook-three",
          handle: "third-cook",
          display_name: "Third Cook",
        },
      },
    ],
    ingredients: [
      {
        id: "sugar-line",
        ingredient_id: "sugar",
        canonical_name: "Granulated sugar",
        display_name: "White sugar",
        measure: {
          kind: "exact",
          value: "140.0000",
          unit: {
            id: "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
            key: "gram",
            dimension: "mass",
            canonical_label: "gram",
            plural_label: "grams",
            symbol: "g",
            display_style: "symbol",
            active: true,
          },
          display_unit: "g",
          display: "140 g",
        },
        preparation_notes: "divided",
        display_order: 0,
      },
      {
        id: "salt-line",
        ingredient_id: "salt",
        canonical_name: "Salt",
        display_name: "Salt",
        measure: {
          kind: "qualitative",
          value: "unspecified",
          unit: null,
          display_unit: null,
          display: "Amount not specified",
        },
        preparation_notes: null,
        display_order: 1,
      },
    ],
    instructions: [
      {
        id: "step-one",
        title: null,
        text: "Heat the oven and prepare the pan.",
        display_order: 0,
        actions: [],
      },
      {
        id: "step-two",
        title: null,
        text: "Fold the dry ingredients into the wet mixture.",
        display_order: 1,
        actions: [],
      },
    ],
    ...overrides,
  };
}

function renderDetail(
  recipe: RecipeDetail,
  session: AuthSession = { status: "anonymous" },
  publicPath = `/recipes/${recipe.id}`,
  history: RecipeHistory | null = null,
  showSwapPreview = false,
) {
  return render(
    <AuthSessionProvider initialSession={session}>
      <RecipeDetailView
        editAction={{
          activeDrafts: { adaptation: false, revision: false },
          errorMessage: null,
          pendingIntent: null,
        }}
        history={history}
        onRequestEdit={vi.fn()}
        publicPath={publicPath}
        recipe={recipe}
        showSwapPreview={showSwapPreview}
      />
    </AuthSessionProvider>,
  );
}

function structuredAction(
  id: string,
  verb: string,
  displayOrder: number,
  ingredientOccurrenceIds: string[] = [],
): RecipeInstructionAction {
  return {
    id,
    action_type: {
      id: `type-${id}`,
      key: verb,
      canonical_verb: verb,
      active: true,
    },
    display_order: displayOrder,
    ingredient_occurrence_ids: ingredientOccurrenceIds,
    duration: null,
    temperature: null,
  };
}

beforeEach(() => {
  vi.clearAllMocks();
  window.history.replaceState(null, "", "/");
  mocks.fetchRecipeViewerState.mockResolvedValue({
    can_revise: false,
    recipe_version_id: "carrot-v2",
    saved: false,
    rating: null,
  });
  mocks.fetchCookFollowState.mockResolvedValue({
    cook_id: "cook-two",
    follower_count: 3,
    following: false,
  });
});

describe("RecipeDetailView", () => {
  it("loads swaps once on demand and preserves gathering, tab and focus on close", async () => {
    const recipe = detail({ id: "cake", title: "Carrot Walnut Snack Cake" });
    const sugar = recipe.ingredients[0];
    recipe.ingredients = [
      { ...sugar, id: "another-line", preparation_notes: "for topping" },
      sugar,
      recipe.ingredients[1],
    ];
    let resolve!: (value: unknown) => void;
    mocks.fetchRecipeSubstitutions.mockReturnValueOnce(
      new Promise((done) => { resolve = done; }),
    );
    renderDetail(recipe, undefined, undefined, null, true);
    const gathered = screen.getByLabelText("Mark Salt as gathered");
    fireEvent.click(gathered);
    const trigger = screen.getByRole("button", { name: "Explore swaps" });
    expect(mocks.fetchRecipeSubstitutions).not.toHaveBeenCalled();
    fireEvent.click(trigger);
    const panel = screen.getByRole("dialog", { name: "Explore swaps" });
    expect(within(panel).getByRole("status")).toHaveTextContent("Loading");
    expect(within(panel).getByRole("button", { name: "Close swaps" })).toHaveFocus();
    expect(document.body.style.overflow).toBe("hidden");
    fireEvent.keyDown(panel, { key: "Escape" });
    expect(trigger).toHaveFocus();
    expect(document.body.style.overflow).toBe("");
    fireEvent.click(trigger);
    resolve({
      recipe_version_id: "cake",
      options: [{
        recipe_ingredient_id: "sugar-line",
        kind: "comparison",
        title: "Less white sugar",
        description: "For 8 servings, the adaptation uses 140 g of white sugar and pecans.",
        target_version_id: "pecan-cake",
      }],
    });
    const compare = await screen.findByRole("link", { name: "Compare versions" });
    expect(compare).toHaveAttribute("href", "/recipes/pecan-cake/compare?base_version_id=cake");
    const select = screen.getByRole("combobox", { name: "Ingredient" });
    expect(select).toHaveValue("sugar-line");
    expect(select).toHaveTextContent("1. White sugar · 140 g, for topping");
    fireEvent.change(select, { target: { value: "another-line" } });
    expect(screen.getByText("No example for White sugar")).toBeVisible();
    expect(compare).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Close swaps" }));
    expect(gathered).toBeChecked();
    expect(trigger).toHaveFocus();
    expect(screen.getByRole("tab", { name: "Recipe" })).toHaveAttribute("aria-selected", "true");
    fireEvent.click(trigger);
    expect(screen.getByText("Less white sugar")).toBeVisible();
    expect(mocks.fetchRecipeSubstitutions).toHaveBeenCalledTimes(1);
    expect(mocks.fetchRecipeSubstitutions).toHaveBeenCalledWith("cake", expect.any(AbortSignal));
    expect(mocks.fetchRecipeViewerState).not.toHaveBeenCalled();
  });

  it("keeps failure and retry inside the panel and never offers to apply guidance", async () => {
    mocks.fetchRecipeSubstitutions
      .mockRejectedValueOnce(new Error("private error details"))
      .mockResolvedValueOnce({
        recipe_version_id: "carrot-v2",
        options: [{
          recipe_ingredient_id: "salt-line",
          kind: "guidance",
          title: "Check the instructions",
          description: "Review the steps by hand.",
          target_version_id: null,
        }],
      });
    renderDetail(detail(), undefined, undefined, null, true);
    fireEvent.click(screen.getByRole("button", { name: "Explore swaps" }));
    const panel = within(screen.getByRole("dialog"));
    expect(await panel.findByRole("alert")).not.toHaveTextContent("private error");
    const retry = panel.getByRole("button", { name: "Try again" });
    retry.focus();
    fireEvent.click(retry);
    expect(await panel.findByText("Review the steps by hand.")).toBeVisible();
    expect(panel.getByRole("button", { name: "Close swaps" })).toHaveFocus();
    expect(panel.queryByRole("link")).toBeNull();
    expect(panel.queryByRole("button", { name: /apply|draft/i })).toBeNull();
    expect(mocks.fetchRecipeSubstitutions).toHaveBeenCalledTimes(2);
  });

  it("aborts on unmount and treats unknown ingredient rows as unavailable", async () => {
    mocks.fetchRecipeSubstitutions.mockReturnValueOnce(new Promise(() => {}));
    const first = renderDetail(detail(), undefined, undefined, null, true);
    fireEvent.click(screen.getByRole("button", { name: "Explore swaps" }));
    const signal = mocks.fetchRecipeSubstitutions.mock.calls[0][1];
    first.unmount();
    expect(signal.aborted).toBe(true);
    mocks.fetchRecipeSubstitutions.mockResolvedValueOnce({
      recipe_version_id: "other",
      options: [{
        recipe_ingredient_id: "stale-line",
        kind: "comparison",
        title: "Hidden",
        description: "Inaccessible example",
        target_version_id: "secret",
      }],
    });
    renderDetail(detail({ id: "other" }), undefined, undefined, null, true);
    fireEvent.click(screen.getByRole("button", { name: "Explore swaps" }));
    const panel = within(screen.getByRole("dialog"));
    expect(await panel.findByText(/no swap examples are available/i)).toBeVisible();
    expect(panel.queryByRole("link")).toBeNull();
    expect(panel.queryByText("Hidden")).toBeNull();
  });

  it("keeps anonymous browsing, detail, recipe history, and comparison public", () => {
    const { container } = renderDetail(detail());
    expect(screen.queryByRole("button", { name: "Explore swaps" })).toBeNull();
    expect(mocks.fetchRecipeSubstitutions).not.toHaveBeenCalled();

    expect(
      screen.getByRole("heading", {
        name: /lower-sugar pecan carrot cake/i,
        level: 1,
      }),
    ).toBeInTheDocument();
    expect(
      screen.getByText("Adaptation · Published version 1", {
        selector: ".recipe-detail__version-badge",
      }),
    ).toBeVisible();
    expect(screen.queryByText("Recipe", { selector: ".eyebrow" })).toBeNull();
    expect(container.querySelector(".recipe-detail__artwork")).toHaveAttribute(
      "aria-hidden",
      "true",
    );
    expect(
      screen.getByLabelText(/4\.5 out of 5 from 2 ratings/i),
    ).toBeInTheDocument();
    expect(container.querySelector(".rating-summary__label")).toBeNull();
    expect(container.querySelector(".rating-summary__stars")).toHaveTextContent(
      "★★★★★",
    );
    expect(
      within(
        container.querySelector(".recipe-detail__member-actions")!,
      ).getByText("876 saves"),
    ).toBeVisible();
    expect(screen.getByText("1 hr 25 min")).toBeVisible();
    expect(screen.getByText("25 min")).toBeVisible();
    expect(screen.getByText("Medium")).toBeVisible();
    expect(screen.getByRole("button", { name: "Save recipe" })).toBeVisible();
    expect(screen.getByRole("button", { name: "Rate recipe" })).toBeVisible();
    expect(
      screen.queryByRole("region", { name: /save and rate this recipe/i }),
    ).toBeNull();
    expect(screen.queryByTestId("view-tracker")).toBeNull();
    expect(mocks.fetchRecipeViewerState).not.toHaveBeenCalled();
    expect(
      screen.queryByRole("link", { name: /see what changed/i }),
    ).toBeNull();
    expect(
      screen.queryByRole("region", { name: "Recipe family context" }),
    ).toBeNull();
    expect(screen.getByText("140 g")).toBeInTheDocument();
    expect(screen.getByLabelText("Mark White sugar as gathered")).toBeVisible();
    const ingredients = screen
      .getByRole("heading", { name: "Ingredients", level: 2 })
      .closest("section");
    expect(ingredients).not.toBeNull();
    expect(within(ingredients!).queryByText("8 servings")).toBeNull();
    const tabs = screen.getByRole("tablist", { name: "Recipe sections" });
    const recipeTab = within(tabs).getByRole("tab", { name: "Recipe" });
    const notesTab = within(tabs).getByRole("tab", { name: "Notes" });
    const familyTab = within(tabs).getByRole("tab", { name: "Family" });
    expect(recipeTab).toHaveAttribute("aria-selected", "true");
    expect(notesTab).toHaveAttribute("aria-selected", "false");
    expect(familyTab).toHaveAttribute("aria-selected", "false");
    const followLink = screen.getByRole("link", { name: "Follow" });
    expect(followLink).toHaveAttribute(
      "href",
      "/sign-in?return_to=%2Frecipes%2Fcarrot-v2",
    );
    const followControl = followLink.closest(".cook-follow-control");
    const authorRow = followLink.closest(".recipe-detail__author-row");
    expect(authorRow).not.toBeNull();
    expect(followControl?.parentElement).toBe(authorRow);
    expect(authorRow?.lastElementChild).toBe(followControl);
    const categories = screen.getByRole("list", {
      name: "Categories for Lower-Sugar Pecan Carrot Cake",
    });
    expect(within(categories).getByText("Baking")).toBeVisible();
    expect(within(categories).getByText("Dessert")).toBeVisible();
    expect(within(categories).queryByRole("link")).not.toBeInTheDocument();
    expect(screen.queryByText(/catalog name:/i)).toBeNull();
    expect(
      screen.getAllByRole("link", { name: "Second Cook" })[0],
    ).toHaveAttribute("href", "/cooks/second-cook");
    expect(
      container.querySelector(".recipe-detail__parent-context"),
    ).toHaveTextContent("Based on Carrot Walnut Snack Cake by First Cook");
    expect(
      screen.getAllByRole("link", { name: "First Cook" })[0],
    ).toHaveAttribute("href", "/cooks/first-cook");

    const instructions = screen
      .getByRole("heading", { name: /instructions/i })
      .closest("section");
    expect(instructions).not.toBeNull();
    expect(within(instructions!).getAllByRole("listitem")).toHaveLength(2);
    expect(
      within(instructions!).queryByText(/cooking actions added/i),
    ).toBeNull();
    expect(instructions).not.toHaveTextContent(
      /Inputs:|Duration:|Temperature:/,
    );

    fireEvent.click(notesTab);
    expect(notesTab).toHaveAttribute("aria-selected", "true");
    expect(
      screen.getByRole("heading", { name: "Notes from Second Cook" }),
    ).toBeVisible();
    expect(
      screen.getByText("No notes were added for this recipe."),
    ).toBeVisible();
    expect(
      screen.getByRole("tabpanel", { name: "Notes" }).querySelector(".eyebrow"),
    ).toBeNull();

    fireEvent.keyDown(notesTab, { key: "ArrowRight" });
    expect(familyTab).toHaveFocus();
    expect(familyTab).toHaveAttribute("aria-selected", "true");
    expect(
      screen
        .getByRole("tabpanel", { name: "Family" })
        .querySelector(".eyebrow"),
    ).toBeNull();
    const familyPanel = screen.getByRole("tabpanel", { name: "Family" });
    expect(
      within(familyPanel).getByLabelText(
        "Selected published recipe: Lower-Sugar Pecan Carrot Cake",
      ),
    ).toHaveTextContent("Lower-Sugar Pecan Carrot Cake");
    expect(
      within(familyPanel).getByText(
        "Recipe history is unavailable right now. The open recipe is still available.",
      ),
    ).toBeVisible();
    expect(
      within(familyPanel).getByRole("link", { name: "Carrot Walnut Snack Cake" }),
    ).toHaveAttribute("href", "/recipes/carrot-v1");
  });

  it("renders deleted attribution and an unavailable parent without leaking links or comparison", () => {
    renderDetail(
      detail({
        author: {
          id: "deleted-id",
          handle: null,
          display_name: "Deleted cook",
        },
        parent: null,
        children: [],
      }),
    );

    expect(
      screen.getAllByText("Deleted cook", { exact: true }),
    ).not.toHaveLength(0);
    expect(screen.queryByRole("link", { name: "Deleted cook" })).toBeNull();
    expect(
      screen.getAllByText("Source unavailable", { exact: true }),
    ).toHaveLength(2);
    expect(
      screen.queryByRole("link", { name: /see what changed/i }),
    ).toBeNull();
    fireEvent.click(screen.getByRole("tab", { name: "Family" }));
    const familyPanel = screen.getByRole("tabpanel", { name: "Family" });
    expect(
      within(familyPanel).queryByText("Carrot Walnut Snack Cake"),
    ).toBeNull();
    expect(within(familyPanel).queryByText("First Cook")).toBeNull();
    expect(within(familyPanel).getByText("Source unavailable")).toBeVisible();
    expect(
      within(familyPanel).getByLabelText(
        "Selected published recipe: Lower-Sugar Pecan Carrot Cake",
      ),
    ).toBeInTheDocument();
  });

  it("renders the legacy Demo Cook identity without a profile link", () => {
    renderDetail(
      detail({
        author: {
          id: "1fc5b3b8-cf73-54ce-b5d6-ed3c30df9fd9",
          handle: null,
          display_name: "Demo Cook",
        },
      }),
    );

    expect(screen.getAllByText("Demo Cook", { exact: true })).not.toHaveLength(
      0,
    );
    expect(screen.queryByRole("link", { name: "Demo Cook" })).toBeNull();
  });

  it("hydrates private controls only after the authenticated member state loads", async () => {
    const { container } = renderDetail(detail(), member);

    expect(
      screen.getByRole("region", { name: /member recipe actions/i }),
    ).toHaveTextContent(/loading your saved, rating, and editing options/i);
    expect(
      await screen.findByRole("region", { name: /save and rate this recipe/i }),
    ).toBeVisible();
    expect(mocks.fetchRecipeViewerState).toHaveBeenCalledWith(
      "carrot-v2",
      expect.any(AbortSignal),
    );
    expect(
      screen.getByRole("button", { name: /save recipe/i }),
    ).toHaveAttribute("aria-pressed", "false");
    expect(
      screen.getByRole("button", { name: /make your own version/i }),
    ).toBeVisible();
    expect(screen.getByTestId("view-tracker")).toHaveTextContent("carrot-v2");
    const socialRow = container.querySelector<HTMLElement>(
      ".recipe-detail__social-row",
    );
    expect(socialRow).not.toBeNull();
    expect(
      within(socialRow!).getByLabelText(/4\.5 out of 5 from 2 ratings/i),
    ).toBeVisible();
    expect(within(socialRow!).getByText("876 saves")).toBeVisible();
    const publicationRow = container.querySelector<HTMLElement>(
      ".recipe-detail__label-row",
    );
    expect(publicationRow).not.toBeNull();
    expect(
      within(publicationRow!).getByRole("button", { name: "Report recipe" }),
    ).toBeVisible();
  });

  it("keeps prose primary while rendering ordered action structure and exact ingredient occurrences", () => {
    const recipe = detail();
    const mix = structuredAction("mix", "mix", 0, ["sugar-line"]);
    mix.duration = {
      kind: "exact",
      value: "5.0000",
      unit: {
        id: "minute-unit",
        key: "minute",
        dimension: "time",
        canonical_label: "minute",
        plural_label: "minutes",
        symbol: "min",
        display_style: "word",
        active: true,
      },
      display_unit: "minutes",
      display: "5 minutes",
    };
    const unavailableIngredientId = "99999999-9999-4999-8999-999999999999";
    const fold = structuredAction("fold", "fold", 1, [unavailableIngredientId]);
    fold.action_type.active = false;
    const line = structuredAction("line", "line", 2, []);
    recipe.instructions[0].title = "Prepare the pan";
    recipe.instructions[0].actions = [line, fold, mix];

    renderDetail(recipe);

    expect(
      screen.getByText("Heat the oven and prepare the pan."),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("heading", { name: "Prepare the pan" }),
    ).toBeVisible();
    expect(screen.getByRole("tab", { name: "Steps" })).toHaveAttribute(
      "aria-selected",
      "true",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Cooking breakdown" }));
    const actions = screen.getByRole("list", {
      name: "Cooking breakdown for step 1",
    });
    const rendered = within(actions).getAllByRole("listitem");
    expect(rendered).toHaveLength(3);
    expect(within(rendered[0]).getByText("Mix")).toBeInTheDocument();
    expect(within(rendered[0]).getByText("White sugar")).toBeInTheDocument();
    expect(within(rendered[0]).getByText("5 minutes")).toBeInTheDocument();
    expect(within(rendered[1]).getByText("Fold")).toBeInTheDocument();
    expect(
      within(rendered[1]).getByText("Previously used action"),
    ).toBeInTheDocument();
    expect(
      within(rendered[1]).getByText("Ingredient no longer available"),
    ).toBeInTheDocument();
    expect(within(rendered[2]).getByText("Line pan")).toBeInTheDocument();
    expect(
      within(rendered[2]).getByText("No ingredient linked"),
    ).toBeInTheDocument();
    expect(actions).not.toHaveTextContent(unavailableIngredientId);
    expect(actions).not.toHaveTextContent(
      /Inputs:|Duration:|Temperature:|Historical action/,
    );
    fireEvent.click(screen.getByRole("tab", { name: "Steps" }));
    expect(
      screen.getByText("Heat the oven and prepare the pan."),
    ).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    expect(
      screen.getByText("No notes were added for this recipe."),
    ).toBeVisible();
  });

  it("renders authored recipe notes in the Notes tab", () => {
    renderDetail(
      detail({
        notes: "Rest the cake completely before adding the glaze.",
      }),
    );

    fireEvent.click(screen.getByRole("tab", { name: "Notes" }));
    expect(
      screen.getByText("Rest the cake completely before adding the glaze."),
    ).toBeVisible();
    expect(
      screen.queryByText("No notes were added for this recipe."),
    ).toBeNull();
  });

  it("derives an adapted revision's unavailable source from readable history", () => {
    const revisedAdaptation = detail({
      adaptation_source: null,
      declared_change_reason: "update",
      edition_number: 2,
      parent: null,
      parent_version_id: null,
      previous_version_id: "carrot-v1",
      relation_kind: "revision",
    });
    const history: RecipeHistory = {
      adaptations: [],
      adaptations_truncated: false,
      current_version_id: "carrot-v2",
      editions: [
        {
          adaptation_source_version_id: "hidden-source-v1",
          author: revisedAdaptation.author,
          declared_change_reason: null,
          edition_number: 1,
          id: "carrot-v1",
          is_current: false,
          previous_version_id: null,
          published_at: "2026-08-20T12:00:00Z",
          recipe_id: revisedAdaptation.recipe_id,
          relation_kind: "adaptation",
          title: "First adapted carrot cake",
        },
        {
          adaptation_source_version_id: "hidden-source-v1",
          author: revisedAdaptation.author,
          declared_change_reason: "update",
          edition_number: 2,
          id: revisedAdaptation.id,
          is_current: true,
          previous_version_id: "carrot-v1",
          published_at: revisedAdaptation.published_at,
          recipe_id: revisedAdaptation.recipe_id,
          relation_kind: "revision",
          title: revisedAdaptation.title,
        },
      ],
      editions_truncated: false,
      recipe_id: revisedAdaptation.recipe_id,
      selected_version_id: revisedAdaptation.id,
    };

    renderDetail(
      revisedAdaptation,
      { status: "anonymous" },
      `/recipes/${revisedAdaptation.id}`,
      history,
    );

    expect(
      screen.getByText("Adaptation · Published version 2", {
        selector: ".recipe-detail__version-badge",
      }),
    ).toBeVisible();
    expect(
      screen.getByText("Source unavailable", {
        selector: ".recipe-detail__parent-context",
      }),
    ).toBeVisible();

    fireEvent.click(screen.getByRole("tab", { name: "Family" }));
    const familyPanel = screen.getByRole("tabpanel", { name: "Family" });
    fireEvent.click(
      within(familyPanel).getByRole("button", {
        name: "Show First adapted carrot cake in recipe history",
      }),
    );
    expect(within(familyPanel).getByText("Source unavailable")).toBeVisible();
    expect(within(familyPanel).queryByText("hidden-source-v1")).toBeNull();
  });

  it("labels an exact older edition and links to the readable stable current route", () => {
    const current = {
      id: "carrot-v3",
      version_number: 3,
      title: "Current carrot cake",
      author: detail().author,
    };
    renderDetail(detail({ current_version: current, is_current: false }));

    const notice = screen.getByRole("complementary", {
      name: "Recipe version notice",
    });
    expect(notice).toHaveTextContent("older published version");
    expect(within(notice).getByRole("link", { name: "View the current version" })).toHaveAttribute(
      "href",
      "/recipes/current/carrot-recipe",
    );
  });

  it("preserves the stable detail path in follow authentication", () => {
    renderDetail(
      detail(),
      { status: "anonymous" },
      "/recipes/current/carrot-recipe",
    );
    expect(screen.getByRole("link", { name: "Follow" })).toHaveAttribute(
      "href",
      "/sign-in?return_to=%2Frecipes%2Fcurrent%2Fcarrot-recipe",
    );
    expect(screen.queryByRole("complementary", { name: "Recipe version notice" })).toBeNull();
  });

  it("renders honest empty aggregate and recipe-history states without exposing private controls", () => {
    renderDetail(
      detail({
        average_rating: null,
        adaptation_source: null,
        declared_change_reason: null,
        edition_number: 1,
        is_current: true,
        rating_count: 0,
        parent_version_id: null,
        parent: null,
        previous_version_id: null,
        relation_kind: "original",
        children: [],
        version_number: 1,
      }),
    );

    expect(screen.getByLabelText(/no ratings yet/i)).toBeInTheDocument();
    expect(
      screen.getByText("Original", {
        selector: ".recipe-detail__version-badge",
      }),
    ).toBeVisible();
    fireEvent.click(screen.getByRole("tab", { name: "Family" }));
    expect(
      screen.getByText(/no readable later versions or adaptations are available/i),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("link", { name: /see what changed/i }),
    ).toBeNull();
    expect(screen.queryByRole("link", { name: /based on/i })).toBeNull();
  });
});
