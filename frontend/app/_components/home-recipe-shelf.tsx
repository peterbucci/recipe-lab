"use client";

import { Info } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";

import { useAuthSession } from "../../features/auth/auth-session-provider";
import type { MemberRecommendationItem } from "../../features/recommendations/recommendations-api";
import { useRecommendations } from "../../features/recommendations/use-recommendations";
import { RecipeCard } from "../../features/recipes/browse/recipe-card";
import { RecipeCardViewerStateProvider } from "../../features/recipes/browse/recipe-card-engagement";
import type { FeaturedRecipeList } from "../../features/recipes/shared/recipe-contracts";
import { parseRecipeCardSummary } from "../../features/recipes/shared/recipe-summary-parser";

const reasonTitle = "Why this recipe?";
const reasons: Record<MemberRecommendationItem["reason_code"], string> = {
  similar_saved: "Uses an ingredient from a recipe you saved.",
  similar_rated: "Uses an ingredient from a recipe you rated highly.",
  similar_adapted: "Uses an ingredient from a recipe you adapted.",
  similar_viewed: "Uses an ingredient from a recipe you viewed.",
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

type Featured = FeaturedRecipeList | null;

const subscribeToHydration = () => () => undefined;
const clientSnapshot = () => true;
const serverSnapshot = () => false;

export function HomeRecipeShelf({ enabled, featured }: { enabled: boolean; featured: Featured }) {
  const { state, sessionExpired } = useAuthSession();
  const userId =
    enabled && !sessionExpired && state.phase === "ready" &&
    state.session.status === "authenticated" && !state.session.temporary
      ? state.session.user.id
      : null;

  return <RecipeShelf key={userId} userId={userId} featured={featured} />;
}

function RecipeShelf({ userId, featured }: { userId: string | null; featured: Featured }) {
  const { refreshSession } = useAuthSession();
  // The session may resolve before this streamed Suspense boundary hydrates.
  const hydrated = useSyncExternalStore(subscribeToHydration, clientSnapshot, serverSnapshot);
  const [requested, setRequested] = useState(false);
  const { data, phase, retry } = useRecommendations(
    requested ? userId : null,
    parseRecipeCardSummary,
  );
  const available = hydrated && userId !== null && data?.mode !== "disabled";
  const viewAllRef = useRef<HTMLAnchorElement>(null);
  const forYouRef = useCallback((button: HTMLButtonElement | null) => {
    if (!button) return;
    // If the server rolls back the feature, keep keyboard focus on the shelf.
    return () => {
      if (document.activeElement === button) viewAllRef.current?.focus();
    };
  }, []);

  // A suspended tab can return to a different account, including from the back/forward cache.
  useEffect(() => {
    if (!available) return;
    let refreshPending = false;
    function hide() {
      refreshPending = true;
      setRequested(false);
    }
    function resume() {
      if (refreshPending) {
        refreshPending = false;
        void refreshSession();
      }
    }
    function visibilityChanged() {
      if (document.hidden) hide();
      else resume();
    }
    document.addEventListener("visibilitychange", visibilityChanged);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", resume);
    return () => {
      document.removeEventListener("visibilitychange", visibilityChanged);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", resume);
    };
  }, [available, refreshSession]);

  const loading = phase === "loading";
  const matches = data?.mode === "for_you" && data.items.length > 0 ? data.items : null;
  const title = matches ? "Recipes for you" : "Featured recipes";
  const items =
    matches ?? featured?.items.slice(0, 4).map((recipe) => ({ recipe, reason_code: null }));

  let status = "";
  if (loading) {
    status = "Finding recipes for you…";
  } else if (matches) {
    status = "Showing recipes for you.";
  } else if (phase === "error") {
    status = "We couldn't load suggestions. Choose “For you” to try again.";
  } else if (data && available) {
    status = "No matches yet. Save a recipe you like to help us find suggestions.";
  }

  return (
    <section
      className="home-content-section home-featured-recipes"
      aria-labelledby="home-featured-heading"
      data-selectable={available || undefined}
    >
      <header className="home-content-section__heading">
        <h1 className="home-content-section__title" id="home-featured-heading">
          {title}
        </h1>
        {available ? (
          <div className="home-shelf-switch" role="group" aria-label="Choose recipes">
            <button
              type="button"
              aria-pressed={!matches && !loading}
              onClick={() => setRequested(false)}
            >
              Featured
            </button>
            <button
              ref={forYouRef}
              type="button"
              aria-busy={loading}
              aria-pressed={Boolean(matches) || loading}
              onClick={() => {
                if (!requested) setRequested(true);
                else if (!matches && !loading) retry();
              }}
            >
              {loading && <span className="loading-spinner" aria-hidden="true" />}
              For you
            </button>
          </div>
        ) : null}
        <Link className="text-link" href="/recipes" ref={viewAllRef}>
          View all <span aria-hidden="true">→</span>
        </Link>
      </header>

      {available ? (
        <p className={loading || matches ? "visually-hidden" : "home-shelf-status"} role="status">
          {status}
        </p>
      ) : null}
      {!items ? (
        <div
          aria-label="Featured recipes unavailable"
          className="home-section-state home-section-state--unavailable"
        >
          <p>Unavailable</p>
        </div>
      ) : items.length === 0 ? (
        <div className="home-section-state">
          <p>No recipes are featured right now.</p>
          <Link href="/recipes">Browse the full recipe collection</Link>
        </div>
      ) : (
        <ul
          className="recipe-grid home-featured-recipes__grid"
          aria-label={title}
          aria-busy={loading}
        >
          <RecipeCardViewerStateProvider
            key={title}
            recipeVersionIds={items.map(({ recipe }) => recipe.id)}
          >
            {items.map(({ recipe, reason_code }) => (
              <RecipeCard
                key={recipe.id}
                destination={reason_code ? "exact" : "current"}
                engagement={{
                  averageRating: recipe.average_rating,
                  ratingCount: recipe.rating_count,
                  saveCount: recipe.save_count,
                }}
                recipe={recipe}
                artworkAction={reason_code ? <RecipeReason code={reason_code} /> : undefined}
              />
            ))}
          </RecipeCardViewerStateProvider>
        </ul>
      )}
    </section>
  );
}
