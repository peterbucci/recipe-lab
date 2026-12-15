"use client";

import { Settings2 } from "lucide-react";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState, useSyncExternalStore } from "react";

import { useAuthSession } from "../../features/auth/auth-session-provider";
import { RecommendationSettingsPanel } from "../../features/recommendations/recommendation-settings-panel";
import {
  useRecommendations,
  useRecommendationSettings,
} from "../../features/recommendations/use-recommendations";
import { RecipeCardViewerStateProvider } from "../../features/recipes/browse/recipe-card-engagement";
import type { FeaturedRecipeList } from "../../features/recipes/shared/recipe-contracts";
import { parseRecipeCardSummary } from "../../features/recipes/shared/recipe-summary-parser";
import { ShelfCard } from "./home-recipe-shelf-card";

type Featured = FeaturedRecipeList | null;

const subscribeToHydration = () => () => undefined;
const clientSnapshot = () => true;
const serverSnapshot = () => false;

export function HomeRecipeShelf({ enabled, featured }: { enabled: boolean; featured: Featured }) {
  const { state, sessionExpired, refreshSession } = useAuthSession();
  const [suspended, setSuspended] = useState(false);
  const userId =
    enabled && !sessionExpired && state.phase === "ready" &&
    state.session.status === "authenticated" && !state.session.temporary
      ? state.session.user.id
      : null;

  // A suspended tab can return to a different account, including from the back/forward cache.
  useEffect(() => {
    if (!enabled) return;
    let refreshPending = false;
    function hide() {
      refreshPending = true;
      setSuspended(true);
    }
    function resume() {
      if (refreshPending) {
        refreshPending = false;
        void refreshSession();
        setSuspended(false);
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
  }, [enabled, refreshSession]);

  const activeId = suspended ? null : userId;
  return <RecipeShelf key={activeId} userId={activeId} featured={featured} />;
}

function RecipeShelf({ userId, featured }: { userId: string | null; featured: Featured }) {
  // The session may resolve before this streamed Suspense boundary hydrates.
  const hydrated = useSyncExternalStore(subscribeToHydration, clientSnapshot, serverSnapshot);
  const [requested, setRequested] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const grid = useRef<HTMLUListElement>(null);
  const preferences = useRecommendationSettings(hydrated ? userId : null);
  const settings = preferences.data;
  const { data, phase, retry } = useRecommendations(
    requested && settings?.personalized ? userId : null,
    parseRecipeCardSummary,
  );
  const available = hydrated && userId !== null &&
    preferences.phase !== "disabled" && phase !== "disabled" && data?.mode !== "disabled";
  const selectable = available && settings?.personalized;
  const viewAllRef = useRef<HTMLAnchorElement>(null);
  const forYouRef = useCallback((button: HTMLButtonElement | null) => {
    if (!button) return;
    // If the server rolls back the feature, keep keyboard focus on the shelf.
    return () => {
      if (document.activeElement === button) viewAllRef.current?.focus();
    };
  }, []);

  const loading = phase === "loading";
  const matches = data?.mode === "for_you" && data.items.length > 0 ? data.items : null;
  const title = matches ? "Recipes for you" : "Featured recipes";
  const items =
    matches ?? featured?.items.slice(0, 4).map((recipe) => ({ recipe, reason_code: null }));

  // Featured is public and can be cached. Never attribute an outdated set or order.
  const sameFeatured = settings && items && settings.featured_version_ids.length === items.length &&
    items.every(({ recipe }, index) => recipe.id === settings.featured_version_ids[index]);
  // Members can give feedback on a signed suggestion without sharing display data.
  const feedbackReceipt = selectable && matches ? data?.receipt ?? null : null;
  let displayReceipt: string | null = null;
  if (selectable && settings.track_displays && settings.collection_enabled) {
    if (matches) displayReceipt = feedbackReceipt;
    else if (sameFeatured) displayReceipt = settings.featured_receipt;
  }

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
        {selectable ? (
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
        {available && (
          <div className="home-shelf-settings">
            {settings ? (
              <button
                type="button"
                aria-label="For you settings"
                aria-haspopup="dialog"
                title="For you settings"
                onClick={() => setPanelOpen(true)}
              >
                <Settings2 size={16} aria-hidden="true" />
                {!selectable && "For you settings"}
              </button>
            ) : preferences.phase === "error" ? (
              <button type="button" onClick={preferences.retry}>Retry settings</button>
            ) : null}
          </div>
        )}
        <Link className="text-link" href="/recipes" ref={viewAllRef}>
          View all <span aria-hidden="true">→</span>
        </Link>
      </header>

      {panelOpen && settings && userId && (
        <RecommendationSettingsPanel
          settings={settings}
          onChange={(next) => {
            preferences.setSettings(next);
            if (settings.revision !== next.revision) setRequested(false);
          }}
          onClose={() => setPanelOpen(false)}
        />
      )}
      {selectable ? (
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
          ref={grid}
          className="recipe-grid home-featured-recipes__grid"
          aria-label={title}
          aria-busy={loading}
        >
          <RecipeCardViewerStateProvider
            key={title}
            recipeVersionIds={items.map(({ recipe }) => recipe.id)}
          >
            {items.map(({ recipe, reason_code }, position) => (
              <ShelfCard
                key={recipe.id}
                recipe={recipe}
                reason={reason_code}
                grid={grid}
                position={position}
                feedbackReceipt={feedbackReceipt}
                displayReceipt={displayReceipt}
                revision={settings?.revision}
                paused={panelOpen}
                hidden={Boolean(
                  reason_code && settings?.hidden.some((item) => item.recipe_id === recipe.recipe_id),
                )}
                onHiddenChange={(hidden) => preferences.setSettings((current) => ({
                  ...current,
                  hidden: hidden
                    ? [...current.hidden, { recipe_id: recipe.recipe_id, title: recipe.title }]
                    : current.hidden.filter((item) => item.recipe_id !== recipe.recipe_id),
                }))}
              />
            ))}
          </RecipeCardViewerStateProvider>
        </ul>
      )}
    </section>
  );
}
