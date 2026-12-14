import { render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const navigationMocks = vi.hoisted(() => ({
  cookies: vi.fn(),
  redirect: vi.fn(),
  replace: vi.fn(),
}));

vi.mock("next/headers", () => ({
  cookies: navigationMocks.cookies,
}));

vi.mock("next/navigation", () => ({
  redirect: navigationMocks.redirect,
  useRouter: () => ({ replace: navigationMocks.replace }),
}));

vi.mock("./_components/home-public-discovery", () => ({
  HomePublicDiscovery: ({ recommendationsEnabled }: { recommendationsEnabled: boolean }) => (
    <section data-recommendations={recommendationsEnabled}>
      <h2>Featured recipes</h2>
    </section>
  ),
}));

import { AuthSessionProvider } from "../features/auth/auth-session-provider";
import HomePage from "./page";

async function renderMemberHome() {
  navigationMocks.cookies.mockResolvedValue({
    get: () => ({ name: "recipe_lab_session", value: "opaque-session" }),
  });
  render(
    <AuthSessionProvider
      initialSession={{
        status: "authenticated",
        user: { id: "cook-id", display_name: "Alice Cook", handle: "alice" },
      }}
    >
      {await HomePage()}
    </AuthSessionProvider>,
  );
}

describe("HomePage", () => {
  afterEach(() => {
    vi.unstubAllEnvs();
  });

  beforeEach(() => {
    navigationMocks.cookies.mockReset();
    navigationMocks.redirect.mockReset();
    navigationMocks.replace.mockReset();
  });

  it("redirects visitors without a session cookie to the recipe catalog", async () => {
    navigationMocks.cookies.mockResolvedValue({ get: () => undefined });
    navigationMocks.redirect.mockImplementation(() => {
      throw new Error("NEXT_REDIRECT");
    });

    await expect(HomePage()).rejects.toThrow("NEXT_REDIRECT");

    expect(navigationMocks.redirect).toHaveBeenCalledWith("/recipes");
  });

  it.each([
    [undefined, "local", "false", false],
    ["1", "production", "false", false],
    ["1", "local", "true", false],
    ["1", "local", "1", false],
    ["1", "local", "false", true],
    ["1", "local", undefined, true],
  ] as const)("reads recommendation flag %s in %s with sandbox %s per request", async (flag, environment, sandbox, enabled) => {
    vi.stubEnv("MEMBER_RECOMMENDATIONS_ENABLED", flag);
    vi.stubEnv("APP_ENVIRONMENT", environment);
    vi.stubEnv("SANDBOX_ENABLED", sandbox);
    await renderMemberHome();
    const heading = await screen.findByRole("heading", { name: "Featured recipes" });
    expect(heading.parentElement).toHaveAttribute("data-recommendations", String(enabled));
  });

  it("keeps the member dashboard for an authenticated session", async () => {
    await renderMemberHome();

    await waitFor(() =>
      expect(screen.getByRole("heading", { name: "Featured recipes" })).toBeInTheDocument(),
    );
    expect(navigationMocks.redirect).not.toHaveBeenCalled();
    expect(navigationMocks.replace).not.toHaveBeenCalled();
    expect(screen.queryByText(/recipes change/i)).not.toBeInTheDocument();
    expect(
      screen.queryByRole("search", { name: "Search recipes from the home page" }),
    ).not.toBeInTheDocument();
    expect(screen.getByLabelText(/alice cook’s recipe lab summary/i)).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "How Recipe Lab works" })).not.toBeInTheDocument();
  });
});
