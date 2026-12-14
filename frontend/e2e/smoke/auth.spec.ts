import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

type MockSession =
  | { status: "anonymous" }
  | {
      status: "onboarding_required" | "authenticated";
      user: { id: string; display_name: string; handle: string | null };
    };

const aliceSession: MockSession = {
  status: "authenticated",
  user: { id: "cook-id", display_name: "Alice Cook", handle: "alice" },
};

async function mockSession(page: Page, readSession: () => MockSession) {
  await page.route(/\/api\/auth\/session(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(readSession()),
    });
  });
}

async function mockEmptyHomeSummary(page: Page) {
  await page.route(/\/api\/my\/dashboard(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        latest_draft: null,
        recent_activity: [],
        stats: {
          active_drafts: 0,
          followers: 0,
          saved_recipes: 0,
          versions_published: 0,
        },
      }),
    });
  });
  await page.route(/\/api\/my\/community-activity(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    const query = new URL(route.request().url()).searchParams;
    const pageNumber = Number.parseInt(query.get("page") ?? "1", 10);
    const pageSize = Number.parseInt(query.get("page_size") ?? "5", 10);
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        items: [],
        page: pageNumber,
        page_size: pageSize,
        total: 0,
        total_pages: 0,
      }),
    });
  });
  await page.route(
    /\/api\/(?:my\/recipes|my\/saved-recipes|ingredient-requests\/mine)(?:\?.*)?$/,
    async (route) => {
      if (route.request().method() !== "GET") {
        await route.continue();
        return;
      }
      const pageSize = Number.parseInt(
        new URL(route.request().url()).searchParams.get("page_size") ?? "3",
        10,
      );
      const pathname = new URL(route.request().url()).pathname;
      const counts = pathname === "/api/ingredient-requests/mine"
        ? {
            all: 0,
            pending: 0,
            approved: 0,
            duplicate: 0,
            rejected: 0,
          }
        : {
            drafts: 0,
            published: 0,
            saved: 0,
            withdrawn: 0,
          };
      await route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({
          counts,
          items: [],
          page: 1,
          page_size: pageSize,
          total: 0,
          total_pages: 0,
        }),
      });
    },
  );
}

async function mockEmptyRecipeViewerStates(page: Page) {
  await page.route(/\/api\/recipes\/viewer-states(?:\?.*)?$/, async (route) => {
    if (route.request().method() !== "GET") {
      await route.continue();
      return;
    }
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: "[]",
    });
  });
}

async function expectNoSeriousAccessibilityViolations(page: Page) {
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations).toEqual([]);
}

test("keeps browsing anonymous and starts sign-in with a keyboard", async ({ page }) => {
  await mockSession(page, () => ({ status: "anonymous" }));
  await page.goto("/");

  await expect(page).toHaveURL("/recipes");
  const signIn = page.getByRole("link", { name: "Sign in", exact: true });
  await expect(signIn).toBeVisible();
  await expect(page.getByRole("heading", { name: "All recipes", level: 1 })).toBeVisible();
  await expect(page.getByRole("link", { name: "Create recipe" })).toHaveCount(0);
  await signIn.focus();
  await expect(signIn).toBeFocused();
  await page.keyboard.press("Enter");

  await expect(page).toHaveURL("/sign-in");
  await expect(page).toHaveTitle("Sign in · Recipe Lab");
  await expect(page.getByRole("heading", { name: "Sign in to Recipe Lab" })).toBeVisible();
  await expect(page.getByText("Recipe Lab account", { exact: true })).toHaveCount(0);
  await expect(page.getByRole("list", { name: "Account benefits" })).toHaveCount(0);
  await expect(
    page.getByRole("link", { name: "Continue to secure sign in", exact: true }),
  ).toBeVisible();
  await page.setViewportSize({ width: 390, height: 844 });
  const actionWidths = await page.locator(".sign-in-card__actions").evaluate((actions) => ({
    container: actions.getBoundingClientRect().width,
    buttons: Array.from(actions.querySelectorAll(".button"), (button) =>
      button.getBoundingClientRect().width),
  }));
  expect(actionWidths.buttons).toHaveLength(2);
  expect(
    actionWidths.buttons.every(
      (buttonWidth) => Math.abs(buttonWidth - actionWidths.container) < 1,
    ),
  ).toBe(true);
  await expect(page.getByRole("link", { name: "Keep browsing" })).toHaveAttribute(
    "href",
    "/recipes",
  );
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    ),
  ).toBe(false);
  await expectNoSeriousAccessibilityViolations(page);
});

test("forwards a signed-in visitor from sign-in to their homepage", async ({ page }) => {
  await mockSession(page, () => aliceSession);
  await mockEmptyHomeSummary(page);
  await mockEmptyRecipeViewerStates(page);
  await page.goto("/recipes");
  await page.evaluate(() => {
    document.cookie = "recipe_lab_session=test-session; Path=/; SameSite=Lax";
  });

  await page.goto("/sign-in?return_to=%2Frecipes%2Fnew");

  await expect(page).toHaveURL("/");
  await expect(page.getByLabel("Account menu for Alice Cook")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Sign in to Recipe Lab" })).toHaveCount(0);
});

test("opens the signed-in account menu and signs out on a phone", async ({ page }) => {
  let session: MockSession = aliceSession;
  await page.setViewportSize({ width: 390, height: 844 });
  await mockSession(page, () => session);
  await mockEmptyHomeSummary(page);
  await mockEmptyRecipeViewerStates(page);
  await page.route("**/api/auth/logout", async (route) => {
    expect(route.request().method()).toBe("POST");
    expect(route.request().headers()["x-csrf-token"]).toBe("csrf-value");
    session = { status: "anonymous" };
    await route.fulfill({ status: 204, body: "" });
  });
  await page.goto("/");
  await page.evaluate(() => {
    document.cookie = "recipe_lab_csrf=csrf-value; Path=/; SameSite=Lax";
  });

  const accountMenu = page.getByLabel("Account menu for Alice Cook");
  await expect(accountMenu).toBeVisible();
  await accountMenu.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByText("@alice", { exact: true })).toBeVisible();
  await expectNoSeriousAccessibilityViolations(page);

  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("link", { name: "Sign in", exact: true })).toBeVisible();
  await expect(page).toHaveURL("/recipes");
  await expect(page.getByRole("link", { name: "Create recipe" })).toHaveCount(0);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth,
    ),
  ).toBe(false);
});

test("validates onboarding and completes account setup", async ({ page }) => {
  let session: MockSession = {
    status: "onboarding_required",
    user: { id: "cook-id", display_name: "Alice Cook", handle: null },
  };
  await mockSession(page, () => session);
  await mockEmptyHomeSummary(page);
  await mockEmptyRecipeViewerStates(page);
  await page.route("**/api/auth/session/profile", async (route) => {
    expect(route.request().method()).toBe("PATCH");
    expect(route.request().headers()["x-csrf-token"]).toBe("csrf-value");
    expect(route.request().postDataJSON()).toEqual({
      display_name: "Alice B. Cook",
      handle: "alice_cook",
    });
    session = {
      status: "authenticated",
      user: { id: "cook-id", display_name: "Alice B. Cook", handle: "alice_cook" },
    };
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify(session),
    });
  });
  await page.goto("/onboarding?return_to=%2F");
  await page.evaluate(() => {
    document.cookie = "recipe_lab_csrf=csrf-value; Path=/; SameSite=Lax";
    document.cookie = "recipe_lab_session=test-session; Path=/; SameSite=Lax";
  });

  await page.getByLabel("Handle").fill("-a");
  await page.getByRole("button", { name: "Finish account setup" }).click();
  await expect(page.getByText("Handle must be between 3 and 30 characters.")).toBeVisible();

  await page.getByLabel("Display name").fill("Alice B. Cook");
  await page.getByLabel("Handle").fill("Alice_Cook");
  await page.getByRole("button", { name: "Finish account setup" }).click();

  await expect(page).toHaveURL("/");
  await expect(page.getByLabel("Account menu for Alice B. Cook")).toBeVisible();
});

test("shows a safe callback error without reflecting provider input", async ({ page }) => {
  await mockSession(page, () => ({ status: "anonymous" }));
  await page.goto("/auth/callback?error=provider-secret-value");

  await expect(page.getByRole("heading", { name: "Connecting your account" })).toBeVisible();
  await expect(
    page.getByRole("alert").filter({ hasText: "We couldn’t sign you in." }),
  ).toContainText("Sign-in could not be completed. Please try again.");
  await expect(page.getByText("provider-secret-value")).toHaveCount(0);
});
