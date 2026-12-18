"use client";

import { ArrowLeftRight, ArrowRight, X } from "lucide-react";
import Link from "next/link";
import { useEffect, useId, useRef, useState } from "react";

import { Dialog } from "../../../shared/ui/overlay-primitives";
import type { RecipeDetail } from "../shared/recipe-contracts";
import { formatIngredientMeasure } from "../shared/recipe-format";
import { exactRecipePath } from "../shared/recipe-paths";
import {
  fetchRecipeSubstitutions,
  type RecipeSubstitutionOptions,
} from "./recipe-substitutions-api";

type PreviewState =
  | { phase: "idle" | "loading" | "failed" }
  | { phase: "ready"; options: RecipeSubstitutionOptions["options"] };

function IngredientPicker({
  recipe,
  options,
}: {
  recipe: RecipeDetail;
  options: RecipeSubstitutionOptions["options"];
}) {
  const [selection, setSelection] = useState<string>();
  const ingredients = recipe.ingredients.map((row, index) => ({
    row,
    position: index + 1,
    option: options.find(
      (item) => item.recipe_ingredient_id.toLowerCase() === row.id.toLowerCase(),
    ),
  }));
  const supported = ingredients.filter((item) => item.option);
  if (!supported.length) {
    return (
      <p role="status">
        No swap examples are available for this version. You can still use the
        regular recipe editor to make your own changes.
      </p>
    );
  }

  const selected = ingredients.find((item) => item.row.id === selection) ?? supported[0];
  const { option } = selected;
  const others = ingredients.filter((item) => !item.option);
  const renderRow = ({ row, position }: (typeof ingredients)[number]) => (
    <option key={row.id} value={row.id}>
      {position}. {row.display_name} · {formatIngredientMeasure(row.measure)}
      {row.preparation_notes ? `, ${row.preparation_notes}` : ""}
    </option>
  );

  return (
    <>
      <label className="recipe-swaps__picker">
        Ingredient
        <select
          value={selected.row.id}
          onChange={(event) => setSelection(event.currentTarget.value)}
        >
          <optgroup label="With examples">{supported.map(renderRow)}</optgroup>
          {others.length ? (
            <optgroup label="Other ingredients">{others.map(renderRow)}</optgroup>
          ) : null}
        </select>
      </label>
      <div className="recipe-swaps__result" aria-live="polite" aria-atomic="true">
        {option ? (
          <>
            <p className="eyebrow">
              {option.kind === "comparison" ? "Published variation" : "Cooking note"}
            </p>
            <h3>{option.title}</h3>
            <p>{option.description}</p>
            {option.kind === "comparison" && option.target_version_id ? (
              <Link
                className="button button--primary"
                href={`${exactRecipePath(option.target_version_id)}/compare?base_version_id=${encodeURIComponent(recipe.id)}`}
                prefetch={false}
              >
                Compare versions <ArrowRight aria-hidden="true" size={16} />
              </Link>
            ) : null}
          </>
        ) : (
          <>
            <h3>No example for {selected.row.display_name}</h3>
            <p>Choose another ingredient or make your own changes in the recipe editor.</p>
          </>
        )}
      </div>
    </>
  );
}

export function RecipeSubstitutionsPanel({ recipe }: { recipe: RecipeDetail }) {
  const headingId = useId();
  const trigger = useRef<HTMLButtonElement>(null);
  const close = useRef<HTMLButtonElement>(null);
  const request = useRef<AbortController | null>(null);
  const [open, setOpen] = useState(false);
  const [preview, setPreview] = useState<PreviewState>({ phase: "idle" });

  // Keep one read across closes. The parent keys this component by exact version.
  useEffect(() => () => request.current?.abort(), []);

  async function load() {
    // The retry button disappears while loading. Keep focus inside the dialog.
    close.current?.focus();
    const controller = new AbortController();
    request.current = controller;
    setPreview({ phase: "loading" });
    try {
      const { options } = await fetchRecipeSubstitutions(recipe.id, controller.signal);
      if (!controller.signal.aborted) setPreview({ phase: "ready", options });
    } catch {
      if (!controller.signal.aborted) setPreview({ phase: "failed" });
    }
  }

  return (
    <>
      <button
        className="recipe-swaps__trigger"
        ref={trigger}
        type="button"
        aria-haspopup="dialog"
        onClick={() => {
          setOpen(true);
          if (preview.phase === "idle") void load();
        }}
      >
        <ArrowLeftRight aria-hidden="true" size={15} />
        Explore swaps
      </button>
      <Dialog
        aria-labelledby={headingId}
        backdropClassName="recipe-swaps__backdrop"
        className="recipe-swaps"
        onOpenChange={setOpen}
        open={open}
        restoreFocusRef={trigger}
      >
        <header>
          <h2 id={headingId}>Explore swaps</h2>
          <button ref={close} type="button" aria-label="Close swaps" onClick={() => setOpen(false)}>
            <X aria-hidden="true" size={20} />
          </button>
        </header>
        <p className="recipe-swaps__recipe">{recipe.title}</p>
        {preview.phase === "ready" ? (
          <IngredientPicker recipe={recipe} options={preview.options} />
        ) : preview.phase === "failed" ? (
          <>
            <p role="alert">We couldn’t load swap examples. Your recipe is unchanged.</p>
            <button className="button button--secondary" type="button" onClick={load}>
              Try again
            </button>
          </>
        ) : (
          <p role="status">Loading swap examples…</p>
        )}
      </Dialog>
    </>
  );
}
