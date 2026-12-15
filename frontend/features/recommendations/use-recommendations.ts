"use client";

import { type SetStateAction, useCallback, useEffect, useState } from "react";

import { ApiTransportError } from "../../shared/api/core";
import {
  fetchMyRecommendations,
  fetchRecommendationSettings,
  type RecipeCardParser,
  type RecommendationSettings,
} from "./recommendations-api";

interface ShelfState<T> {
  userId: string | null;
  generation: number;
  phase: "idle" | "loading" | "ready" | "error" | "disabled";
  data: T | null;
}

function start<T>(userId: string | null, generation: number): ShelfState<T> {
  return { userId, generation, phase: userId === null ? "idle" : "loading", data: null };
}

function useShelfRead<T>(userId: string | null, read: (signal: AbortSignal) => Promise<T>) {
  const [state, setState] = useState(() => start<T>(userId, 0));
  const { generation } = state;
  const retry = useCallback(() => {
    setState((current) => start(current.userId, current.generation + 1));
  }, []);

  // Reset during render so a change of account cannot paint the previous list.
  if (state.userId !== userId) setState(start(userId, generation + 1));

  useEffect(() => {
    if (userId === null) return;
    const controller = new AbortController();
    function finish(phase: ShelfState<T>["phase"], data: T | null) {
      if (controller.signal.aborted) return;
      setState((current) =>
        current.userId === userId && current.generation === generation
          ? { ...current, phase, data }
          : current,
      );
    }

    void read(controller.signal).then(
      (data) => finish("ready", data),
      (error: unknown) => {
        const disabled = error instanceof ApiTransportError && error.status === 403 &&
          error.code === "recommendation_pilot_disabled";
        finish(disabled ? "disabled" : "error", null);
      },
    );
    return () => controller.abort();
  }, [userId, generation, read]);

  return { state, setState, retry };
}

export function useRecommendations(userId: string | null, parseCard: RecipeCardParser) {
  const read = useCallback(
    (signal: AbortSignal) => fetchMyRecommendations(parseCard, signal),
    [parseCard],
  );
  const { state, retry } = useShelfRead(userId, read);
  return { phase: state.phase, data: state.data, retry };
}

export function useRecommendationSettings(userId: string | null) {
  const { state, setState, retry } = useShelfRead(userId, fetchRecommendationSettings);
  const { generation, phase, data } = state;
  const revision = data?.revision;
  const setSettings = useCallback((next: SetStateAction<RecommendationSettings>) => {
    setState((current) => {
      if (current.userId !== userId || current.generation !== generation ||
          !current.data || current.data.revision !== revision) {
        return current;
      }
      return { ...current, data: typeof next === "function" ? next(current.data) : next };
    });
  }, [userId, generation, revision, setState]);
  return { phase, data, retry, setSettings };
}
