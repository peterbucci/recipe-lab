"use client";

import { EyeOff, Info } from "lucide-react";
import { type RefObject, useEffect, useId, useRef, useState } from "react";

import {
  dismissRecommendation,
  type MemberRecommendationItem,
  restoreRecommendation,
} from "../../features/recommendations/recommendations-api";
import { useRecommendationDisplay } from "../../features/recommendations/use-recommendation-displays";
import { RecipeCard } from "../../features/recipes/browse/recipe-card";
import { ApiTransportError } from "../../shared/api/core";

const reasonTitle = "Why this recipe?";
const reasons: Record<MemberRecommendationItem["reason_code"], string> = {
  similar_saved: "Uses an ingredient from a recipe you saved.",
  similar_rated: "Uses an ingredient from a recipe you rated highly.",
  similar_adapted: "Uses an ingredient from a recipe you adapted.",
  similar_viewed: "Uses an ingredient from a recipe you viewed.",
  similar_method: "Shares a cooking method with a recipe in your history.",
  similar_category: "Shares a category with a recipe in your history.",
  related_recipe: "Belongs to the same family as a recipe in your history.",
};

function RecipeReason({ code }: { code: MemberRecommendationItem["reason_code"] }) {
  const id = useId();
  const container = useRef<HTMLDivElement>(null);
  const [show, setShow] = useState<"hover" | "focus" | "tap" | null>(null);

  useEffect(() => {
    if (!show) return;
    function dismiss(event: PointerEvent) {
      if (!container.current?.contains(event.target as Node)) setShow(null);
    }
    function escape(event: KeyboardEvent) {
      if (event.key === "Escape") setShow(null);
    }
    document.addEventListener("pointerdown", dismiss, true);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss, true);
      document.removeEventListener("keydown", escape);
    };
  }, [show]);

  return (
    <div
      className="home-shelf-reason"
      ref={container}
      onPointerEnter={(event) => {
        if (event.pointerType === "mouse") setShow((current) => current ?? "hover");
      }}
      onPointerLeave={(event) => {
        if (event.pointerType === "mouse" && show !== "focus") setShow(null);
      }}
    >
      <button
        type="button"
        aria-label={reasonTitle}
        aria-describedby={id}
        onFocus={() => setShow((current) => current ?? "focus")}
        onBlur={() => setShow(null)}
        onClick={() => setShow((current) => current === "tap" ? null : "tap")}
      >
        <Info aria-hidden="true" size={16} strokeWidth={1.8} />
      </button>
      <span id={id} role="tooltip" hidden={!show}>
        <strong aria-hidden="true">{reasonTitle}</strong>
        {reasons[code]}
      </span>
    </div>
  );
}

interface ShelfCardProps {
  recipe: MemberRecommendationItem["recipe"];
  reason: MemberRecommendationItem["reason_code"] | null;
  grid: RefObject<HTMLUListElement | null>;
  position: number;
  feedbackReceipt: string | null;
  displayReceipt: string | null;
  revision: string | undefined;
  paused: boolean;
  hidden: boolean;
  onHiddenChange: (hidden: boolean) => void;
}

export function ShelfCard({
  recipe, reason, grid, position, feedbackReceipt, displayReceipt, revision, paused, hidden, onHiddenChange,
}: ShelfCardProps) {
  // Undo restores the card in place. Another dismissal needs a fresh receipt.
  const [retired, setRetired] = useState(false);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");
  const request = useRef<AbortController | null>(null);
  const moveFocus = useRef(false);
  const feedback = feedbackReceipt && !retired
    ? { receipt: feedbackReceipt, position, recipe_version_id: recipe.id }
    : null;
  useRecommendationDisplay(
    grid, displayReceipt, position, recipe.id, paused || hidden || retired || pending,
  );

  useEffect(() => () => request.current?.abort(), []);
  useEffect(() => {
    if (!moveFocus.current) return;
    moveFocus.current = false;
    grid.current?.children[position]?.querySelector("button")?.focus();
  }, [grid, position, hidden]);

  async function toggleHidden() {
    if (request.current || !revision || (!hidden && !feedback)) return;
    const controller = new AbortController();
    request.current = controller;
    setPending(true);
    setError("");
    try {
      if (hidden) await restoreRecommendation(recipe.recipe_id, revision, controller.signal);
      else if (feedback) await dismissRecommendation(feedback, controller.signal);
      if (controller.signal.aborted) return;
      moveFocus.current = Boolean(grid.current?.children[position]?.contains(document.activeElement));
      setRetired(true);
      onHiddenChange(!hidden);
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError(failure instanceof ApiTransportError && failure.status === 412
          ? "Settings changed. Refresh the page before retrying."
          : hidden ? "Couldn’t restore. Try again." : "Couldn’t hide. Refresh to retry.");
      }
    } finally {
      request.current = null;
      if (!controller.signal.aborted) setPending(false);
    }
  }

  if (hidden) {
    return (
      <li className="home-shelf-hidden">
        <div>
          <p>Recipe hidden</p>
          <button type="button" onClick={toggleHidden} aria-busy={pending}>
            Undo
          </button>
          {error && <p role="alert">{error}</p>}
        </div>
      </li>
    );
  }

  return (
    <RecipeCard
      destination={reason ? "exact" : "current"}
      engagement={{
        averageRating: recipe.average_rating,
        ratingCount: recipe.rating_count,
        saveCount: recipe.save_count,
      }}
      recipe={recipe}
      artworkAction={reason ? (
        <>
          <RecipeReason code={reason} />
          {feedback && (
            <button
              className="home-shelf-dismiss"
              type="button"
              aria-label={`Not interested in ${recipe.title}`}
              title="Not interested"
              aria-busy={pending}
              onClick={toggleHidden}
            >
              <EyeOff aria-hidden="true" size={16} strokeWidth={1.8} />
            </button>
          )}
          {error && (
            <span className="home-shelf-feedback-error" role="alert">
              {error}
            </span>
          )}
        </>
      ) : undefined}
    />
  );
}
