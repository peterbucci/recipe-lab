"use client";

import type { ReactNode } from "react";

import { useAuthSession } from "./auth-session-provider";

export function DemoRecommendersLink({
  className,
  icon,
}: {
  className: string;
  icon?: ReactNode;
}) {
  const { state } = useAuthSession();
  if (state.phase !== "ready") return null;
  const { session } = state;
  const isDemo = session.status === "anonymous"
    ? session.demo_available
    : session.temporary;
  if (!isDemo) return null;

  // Use a document navigation. This standalone page has no Next.js app shell.
  return (
    <a className={className} href="/recommenders">
      {icon}
      Explore Recommenders
    </a>
  );
}
