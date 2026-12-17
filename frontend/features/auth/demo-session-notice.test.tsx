import { render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AuthSessionProvider } from "./auth-session-provider";
import { DemoRecommendersLink } from "./demo-recommenders-link";
import { DemoSessionNotice } from "./demo-session-notice";

describe("DemoSessionNotice", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("links a temporary member to the authenticated details route", () => {
    vi.setSystemTime(new Date("2026-09-20T19:00:00Z"));
    render(
      <AuthSessionProvider
        initialSession={{
          status: "authenticated",
          temporary: true,
          expires_at: "2026-09-20T19:42:37Z",
          user: {
            id: "demo-id",
            display_name: "Demo cook",
            handle: "demo-cook",
          },
        }}
      >
        <DemoSessionNotice />
        <DemoRecommendersLink className="site-footer__link" />
      </AuthSessionProvider>,
    );

    expect(screen.getByRole("link", { name: "Explore Recommenders" }))
      .toHaveAttribute("href", "/recommenders");
    expect(
      screen.getByRole("link", { name: "View details" }),
    ).toHaveAttribute("href", "/account/demo");
    expect(screen.getByLabelText("Demo account notice")).toHaveTextContent(
      "Demo account · Published work is public · Don’t enter personal or sensitive information · Visit ends by Sun, Sep 20 at 7:42:37 PM GMT · View details",
    );
    expect(screen.getByText("Sun, Sep 20 at 7:42:37 PM GMT")).toHaveAttribute(
      "datetime",
      "2026-09-20T19:42:37Z",
    );
  });

  it("does not appear for an anonymous visitor", () => {
    render(
      <AuthSessionProvider initialSession={{ status: "anonymous" }}>
        <DemoSessionNotice />
        <DemoRecommendersLink className="site-footer__link" />
      </AuthSessionProvider>,
    );
    expect(screen.queryByRole("link", { name: "Explore Recommenders" })).toBeNull();

    expect(screen.queryByLabelText("Demo account notice")).toBeNull();
  });
});
