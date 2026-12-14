"use client";

import { type RefObject, useEffect, useState } from "react";

import { ApiTransportError } from "../../shared/api/core";
import { acknowledgeDisplay, type RecommendationDisplay } from "./recommendations-api";

const DISPLAY_MS = 1_000;

function observeCard(
  card: Element,
  display: RecommendationDisplay,
  signal: AbortSignal,
  confirmed: () => void,
) {
  let ratio = 0;
  let timer: number | undefined;
  let attempts = 0;
  let sending = false;

  function qualifies() {
    if (signal.aborted || !card.isConnected || document.visibilityState !== "visible" ||
      !document.hasFocus()) return false;
    if (ratio >= 0.5) return true;
    // A pointer click can leave focus on a card long after it has scrolled away.
    const active = document.activeElement;
    if (!card.contains(active) || !active?.matches(":focus-visible")) return false;
    if (observer) return ratio > 0;
    const rect = active.getBoundingClientRect();
    return rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.top < innerHeight &&
      rect.right > 0 && rect.left < innerWidth;
  }

  function cancelTimer() {
    window.clearTimeout(timer);
    timer = undefined;
  }

  function update() {
    if (!qualifies()) return cancelTimer();
    if (timer === undefined && !sending && attempts < 2) {
      timer = window.setTimeout(confirm, DISPLAY_MS);
    }
  }

  function intersection(entries: IntersectionObserverEntry[]) {
    for (const entry of entries) {
      ratio = entry.isIntersecting ? entry.intersectionRatio : 0;
      update();
    }
  }

  // Focusing a link or control for the same interval is an equivalent keyboard path.
  const observer = typeof IntersectionObserver === "undefined" ? null :
    new IntersectionObserver(intersection, { threshold: [Number.EPSILON, 0.5] });

  async function confirm() {
    // Honor queued exits before the timer, including exit/re-entry in one frame.
    const elapsed = timer;
    if (observer) intersection(observer.takeRecords());
    if (elapsed === undefined || timer !== elapsed) return;
    if (!qualifies()) return cancelTimer();
    timer = undefined;
    sending = true;
    attempts += 1;
    try {
      await acknowledgeDisplay(display, signal);
      if (!signal.aborted) confirmed();
    } catch (error) {
      // Only retry transient failures, once, after another uninterrupted interval.
      if (error instanceof ApiTransportError &&
        (error.status >= 500 || error.reason === "timeout" || error.reason === "network")) {
        sending = false;
        update();
      }
    }
  }

  observer?.observe(card);
  if (!observer) {
    window.addEventListener("scroll", update, { capture: true, signal });
    window.addEventListener("resize", update, { signal });
  }
  window.addEventListener("blur", cancelTimer, { signal });
  window.addEventListener("focus", update, { signal });
  document.addEventListener("visibilitychange", update, { signal });
  card.addEventListener("focusin", update, { signal });
  card.addEventListener("focusout", update, { signal });
  signal.addEventListener("abort", () => {
    cancelTimer();
    observer?.disconnect();
  }, { once: true });
  update();
}

export function useRecommendationDisplay(
  grid: RefObject<HTMLUListElement | null>,
  receipt: string | null,
  position: number,
  versionId: string,
  paused: boolean,
) {
  const [confirmed, setConfirmed] = useState<RecommendationDisplay | null>(null);
  const current = confirmed && confirmed.receipt === receipt && confirmed.position === position &&
    confirmed.recipe_version_id === versionId ? confirmed : null;
  useEffect(() => {
    const card = grid.current?.children[position];
    if (!receipt || paused || !card || current) return;
    const controller = new AbortController();
    const display = { receipt, recipe_version_id: versionId, position };
    observeCard(card, display, controller.signal, () => setConfirmed(display));
    return () => controller.abort();
  }, [grid, receipt, position, versionId, paused, current]);

  return current;
}
