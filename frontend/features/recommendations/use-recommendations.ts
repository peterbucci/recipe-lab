"use client";

import { useCallback, useEffect, useState } from "react";

import {
  fetchMyRecommendations,
  type MemberRecommendationsResponse,
  type RecipeCardParser,
} from "./recommendations-api";

interface ShelfState {
  userId: string | null;
  generation: number;
  phase: "idle" | "loading" | "ready" | "error";
  data: MemberRecommendationsResponse | null;
}

function start(userId: string | null, generation: number): ShelfState {
  return { userId, generation, phase: userId === null ? "idle" : "loading", data: null };
}

export function useRecommendations(userId: string | null, parseCard: RecipeCardParser) {
  const [state, setState] = useState(() => start(userId, 0));
  const { generation } = state;
  const retry = useCallback(() => {
    setState((current) => start(current.userId, current.generation + 1));
  }, []);

  // Reset during render so a change of account cannot paint the previous list.
  if (state.userId !== userId) setState(start(userId, generation + 1));

  useEffect(() => {
    if (userId === null) return;
    const controller = new AbortController();
    function finish(data: MemberRecommendationsResponse | null) {
      if (controller.signal.aborted) return;
      setState((current) =>
        current.userId === userId && current.generation === generation
          ? { ...current, phase: data ? "ready" : "error", data }
          : current,
      );
    }

    void fetchMyRecommendations(parseCard, controller.signal).then(finish, () => finish(null));
    return () => controller.abort();
  }, [userId, generation, parseCard]);

  return { phase: state.phase, data: state.data, retry };
}
