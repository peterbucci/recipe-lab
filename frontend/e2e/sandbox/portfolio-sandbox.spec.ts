import { randomUUID } from "node:crypto";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "@playwright/test";

const origin = process.env.PLAYWRIGHT_BASE_URL!;
const noStore = /(?:^|,)\s*no-store\s*(?:,|$)/i;
type Draft = { id: string; revision: number };
type Member = { temporary: boolean; expires_at: string; user: { id: string; handle: string; display_name: string }; capabilities: { review_ingredient_requests: boolean; moderate_recipe_reports: boolean } };
type Demo = { expires_at: string; contact_url: string };

async function read<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(new URL(path, origin).toString());
  expect(response.status()).toBe(200);
  expect(response.headers()["cache-control"]).toMatch(noStore);
  return response.json() as Promise<T>;
}

async function mutate<T>(page: Page, path: string, method: string, body: unknown, expected = 200): Promise<T> {
  // The browser supplies its own opaque session and CSRF cookie; no session
  // fixture, provider impersonation, raw trace, or credential artifact is used.
  const result = await page.evaluate(async ({ path, method, body, key }) => {
    const csrf = document.cookie.split("; ").find((entry) => entry.startsWith("recipe_lab_csrf="))?.split("=")[1];
    const response = await fetch(path, { method, credentials: "same-origin",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": decodeURIComponent(csrf ?? ""), "Idempotency-Key": key },
      body: JSON.stringify(body) });
    return { status: response.status, data: response.status === 204 ? null : await response.json() };
  }, { path, method, body, key: randomUUID() });
  expect(result.status).toBe(expected);
  return result.data as T;
}

async function publish(page: Page, draft: Draft) {
  const evidence = await mutate<{ acknowledgement: { preflight_id: string; policy_version: string; result_digest: string }; classification: string }>(
    page, `/api/recipe-drafts/${draft.id}/duplicate-preflights`, "POST", { revision: draft.revision }, 201);
  return mutate<{ recipe_version_id: string; location: string }>(page, `/api/recipe-drafts/${draft.id}/publish`, "POST", {
    revision: draft.revision, community_rules_accepted: true, content_rights_confirmed: true,
    duplicate_review: { preflight_id: evidence.acknowledgement.preflight_id,
      policy_version: evidence.acknowledgement.policy_version, result_digest: evidence.acknowledgement.result_digest,
      decision: evidence.classification === "distinct" ? null : "continue" },
  }, 201);
}

async function checkAccessibility(page: Page) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(result.violations).toEqual([]);
}

test("a visitor can keep an unsaved draft open through navigation and expiry", async ({ page }) => {
  await page.clock.install();
  await page.goto("/sign-in?return_to=%2Frecipes%2Fnew");
  const demo = await read<Demo>(page, "/api/auth/demo");
  const reset = page.getByText(/Everyone shares a reset time/);
  await expect(reset).toContainText(/at most 24 hours and may reset early/);
  await expect(reset.locator("time")).toHaveAttribute("datetime", demo.expires_at);
  await expect(page.getByText(/Anything you publish is public/)).toContainText(/personal or sensitive information/);
  await expect(page.getByRole("link", { name: /^Contact / })).toHaveAttribute("href", demo.contact_url);
  await checkAccessibility(page);
  await page.getByRole("button", { name: "Start the demo", exact: true }).press("Enter");
  await expect(page).toHaveURL(/\/recipes\/drafts\/[0-9a-f-]{36}$/);
  const draftUrl = page.url();
  const notice = page.getByRole("complementary", { name: "Demo account notice" });
  await expect(notice).toBeVisible();
  const session = await read<Member>(page, "/api/auth/session");
  await expect(notice.locator("time")).toHaveAttribute("datetime", session.expires_at);
  const title = page.getByLabel("Title", { exact: true });
  const idea = "An unsaved pear tart";
  await title.fill(idea);
  await expect(page.locator('input[type="file"]')).toHaveCount(0);
  const [message] = await Promise.all([
    page.waitForEvent("dialog").then(async (dialog) => {
      await dialog.dismiss();
      return dialog.message();
    }),
    notice.getByRole("link", { name: "View details" }).press("Enter"),
  ]);
  expect(message).toContain("unsaved recipe changes");
  await expect(page).toHaveURL(draftUrl);
  await expect(title).toHaveValue(idea);
  await title.focus();
  const remaining = Date.parse(session.expires_at) - await page.evaluate(() => Date.now());
  expect(remaining).toBeGreaterThan(0);
  await page.clock.fastForward(remaining + 1000);
  const alert = page.getByRole("alert", { name: "Your demo visit has ended." });
  await expect(alert).toBeFocused();
  const restart = alert.getByRole("link", { name: "Open demo in a new tab" });
  await expect(restart).toHaveAttribute("href", "/sign-in");
  await expect(restart).toHaveAttribute("target", "_blank");
  await alert.getByRole("button", { name: "Stay on this page" }).press("Enter");
  await expect(page.getByRole("button", { name: "Show demo options" })).toBeVisible();
  await expect(page).toHaveURL(draftUrl);
  await expect(title).toHaveValue(idea);
  await expect(title).toBeFocused();
});

async function compareFork(page: Page, originalId: string, originalTitle: string, forkId: string) {
  // Even after a revision, a fork must still compare against the exact version it came from.
  await page.goto(`/recipes/${originalId}`);
  await expect(page.getByRole("complementary", { name: "Demo account notice" })).toBeVisible();
  await page.getByRole("tab", { name: "Family", exact: true }).press("Enter");
  const family = page.getByRole("region", { name: "Recipe history" });
  await expect(family.getByRole("button", {
    name: "Show Fictional revised sample in recipe history",
  })).toBeVisible();
  await family.getByRole("button", {
    name: "Show Fictional visitor adaptation in recipe history",
  }).press("Enter");
  await expect(family.getByRole("heading", { name: "Recipe history" })).toBeFocused();
  const compare = family.getByRole("link", { name: `Compare with ${originalTitle}` });
  const path = `/recipes/${forkId}/compare?base_version_id=${originalId}`;
  await expect(compare).toHaveAttribute("href", path);
  await compare.press("Enter");
  await expect(page).toHaveURL(path);
  const titles = page.locator('[data-comparison-field="title"]');
  await expect(titles.locator("del")).toHaveText(originalTitle);
  await expect(titles.locator("ins")).toHaveText("Fictional visitor adaptation");
}

test("independent visitors use real product permissions and immutable publication", async ({ browser, page }) => {
  test.setTimeout(120_000);
  const otherContext = await browser.newContext({ baseURL: origin });
  // Bound each interaction so a missing control fails before the journey's cleanup.
  otherContext.setDefaultTimeout(10_000);
  otherContext.setDefaultNavigationTimeout(20_000);
  const other = await otherContext.newPage();
  try {
    for (const visitor of [page, other]) {
      await visitor.goto("/sign-in?return_to=%2Frecipes%2Fnew");
      const entry = visitor.getByRole("button", { name: "Start the demo", exact: true });
      await expect(entry).toBeEnabled();
      await entry.focus();
      await expect(entry).toBeFocused();
      await entry.press("Enter");
      await expect(visitor).toHaveURL(/\/recipes\/drafts\/[0-9a-f-]{36}$/);
      const demoNotice = visitor.getByRole("complementary", { name: "Demo account notice" });
      await expect(demoNotice).toBeVisible();
      await expect(visitor.getByRole("contentinfo").getByRole("link", {
        name: "Explore Recommenders",
      })).toHaveAttribute("href", "/recommenders");
      await expect(demoNotice.getByRole("link", { name: "View details" }))
        .toHaveAttribute("href", "/account/demo");
      const noticeAlignment = await demoNotice.evaluate((notice) => {
        const bannerBounds = notice.getBoundingClientRect();
        const copy = notice.querySelector("p");
        if (!copy) throw new Error("Expected the demo notice to contain its expiry copy.");
        const copyBounds = copy.getBoundingClientRect();
        return {
          centerDelta: Math.abs(
            copyBounds.left + copyBounds.width / 2
              - (bannerBounds.left + bannerBounds.width / 2),
          ),
          textAlign: getComputedStyle(copy).textAlign,
        };
      });
      expect(noticeAlignment.centerDelta).toBeLessThan(1);
      expect(noticeAlignment.textAlign).toBe("center");
    }
    const alice = await read<Member>(page, "/api/auth/session");
    const bob = await read<Member>(other, "/api/auth/session");
    expect(alice.temporary && bob.temporary).toBe(true);
    expect(alice.user.id === bob.user.id).toBe(false);
    expect(alice.capabilities).toEqual({ review_ingredient_requests: false, moderate_recipe_reports: false });
    expect(bob.capabilities).toEqual(alice.capabilities);
    const aliceDraftId = new URL(page.url()).pathname.split("/").at(-1)!;
    const bobDraftId = new URL(other.url()).pathname.split("/").at(-1)!;
    expect((await other.request.get(new URL(`/api/recipe-drafts/${aliceDraftId}`, origin).toString())).status()).toBe(404);
    expect((await page.request.get(new URL(`/api/recipe-drafts/${bobDraftId}`, origin).toString())).status()).toBe(404);
    await mutate(other, `/api/recipe-drafts/${aliceDraftId}`, "PUT", { revision: 1, title: "Unauthorized" }, 404);

    const ingredients = await read<{ items: { id: string; canonical_name: string }[] }>(page, "/api/ingredients?q=pecan");
    const units = await read<{ items: { id: string; key: string }[] }>(page, "/api/measurement-units?semantic=ingredient_amount");
    const actions = await read<{ items: { id: string; key: string }[] }>(page, "/api/cooking-action-types");
    const ingredient = ingredients.items.find((item) => /pecan/i.test(item.canonical_name))!;
    const unit = units.items.find((item) => item.key === "g")!;
    const action = actions.items.find((item) => item.key === "mix")!;
    expect(Boolean(ingredient && unit && action)).toBe(true);
    const document = {
      title: `Sandbox pecan sample ${randomUUID().slice(0, 8)}`, servings: "2",
      ingredients: [{ ref: "pecan", selection: { kind: "catalog", ingredient_id: ingredient.id, display_name: ingredient.canonical_name }, measure: { kind: "exact", value: "137", unit_id: unit.id } }],
      instructions: [{ ref: "mix", text: "Mix and serve the fictional sample.", actions: [{ action_type_id: action.id, ingredient_refs: ["pecan"] }] }],
    };
    const saved = await mutate<Draft>(page, `/api/recipe-drafts/${aliceDraftId}`, "PUT", { ...document, revision: 1 });
    const original = await publish(page, saved);
    await page.goto(original.location);
    await expect(page.getByRole("heading", { level: 1, name: document.title })).toBeVisible();

    const fork = await mutate<Draft>(other, "/api/recipe-drafts", "POST", { draft_kind: "adaptation", source_version_id: original.recipe_version_id }, 201);
    const forkSaved = await mutate<Draft>(other, `/api/recipe-drafts/${fork.id}`, "PUT", { ...document, title: "Fictional visitor adaptation", revision: fork.revision });
    const adaptation = await publish(other, forkSaved);
    const renderedFork = await other.goto(adaptation.location);
    expect(renderedFork?.headers()["cache-control"]).toMatch(noStore);
    await expect(other.getByRole("heading", { level: 1, name: "Fictional visitor adaptation" })).toBeVisible();

    const revision = await mutate<Draft>(page, "/api/recipe-drafts", "POST", { draft_kind: "revision", source_version_id: original.recipe_version_id }, 201);
    const revisionSaved = await mutate<Draft>(page, `/api/recipe-drafts/${revision.id}`, "PUT", { ...document, title: "Fictional revised sample", revision: revision.revision });
    const revised = await publish(page, revisionSaved);
    const originalSnapshot = await read<{ title: string }>(other, `/api/recipes/${original.recipe_version_id}`);
    expect(originalSnapshot.title).toBe(document.title);
    await read(other, `/api/recipes/${revised.recipe_version_id}/diff`);
    await compareFork(other, original.recipe_version_id, document.title, adaptation.recipe_version_id);

    await other.goto(revised.location);
    // The anonymous toolbar is also rendered while the visitor's private state loads.
    const actionsPanel = other.getByRole("region", { name: "Save and rate this recipe" });
    const save = actionsPanel.getByRole("button", { name: "Save recipe", exact: true });
    await expect(save).toHaveAttribute("aria-pressed", "false");
    await save.click();
    await expect(save).toHaveAttribute("aria-pressed", "true");
    await actionsPanel.getByRole("button", { name: "Rate recipe", exact: true }).click();
    await actionsPanel.getByRole("button", { name: /^5 stars / }).click();
    await expect(other.getByRole("button", { name: "Change rating, currently 5 stars" })).toBeVisible();
    await other.goto(`/cooks/${alice.user.handle}`);
    await other.getByRole("button", { name: `Follow ${alice.user.display_name}`, exact: true }).click();
    await expect(other.getByRole("button", { name: `Unfollow ${alice.user.display_name}`, pressed: true })).toBeVisible();
    await other.goto("/account/connections?view=following");
    await expect(other.getByRole("list", { name: "Cooks you follow" })).toContainText(`@${alice.user.handle}`);
    await other.goto("/account/settings");
    await expect(other.getByRole("tab", { name: "Profile" })).toBeVisible();
    await expect(other.getByRole("tab", { name: "Danger zone" })).toHaveCount(0);
    await other
      .getByRole("complementary", { name: "Demo account notice" })
      .getByRole("link", { name: "View details" })
      .click();
    await expect(other).toHaveURL("/account/demo");
    await expect(other.getByRole("heading", { level: 1, name: "Temporary by design" })).toBeVisible();
    await expect(other.getByRole("heading", { level: 2, name: "About your demo account" })).toBeVisible();
    const demo = await read<Demo>(other, "/api/auth/demo");
    await expect(other.getByRole("link", { name: /^Contact / })).toHaveAttribute("href", demo.contact_url);
    await expect(other.getByText(/Everyone shares a reset time/).locator("time")).toHaveAttribute("datetime", demo.expires_at);
    await checkAccessibility(other);

    // Keep Bob's UI open in another tab while the browser's shared cookies change.
    const staleTab = await otherContext.newPage();
    await staleTab.goto("/account/demo");
    await expect(staleTab.getByLabel(/Account menu for/)).toBeVisible();
    await other.reload();
    await expect(other.getByRole("heading", { level: 1, name: "Temporary by design" })).toBeVisible();
    expect((await read<Member>(other, "/api/auth/session")).user.id === bob.user.id).toBe(true);
    await other.getByLabel(/Account menu for/).click();
    await other.getByRole("button", { name: "Sign out", exact: true }).click();
    await expect(other).toHaveURL("/recipes");
    const tryDemo = other.getByRole("banner").getByRole("link", { name: "Try the demo", exact: true });
    await expect(tryDemo).toBeVisible();
    expect((await read<{ status: string }>(other, "/api/auth/session")).status).toBe("anonymous");
    expect((await read<Member>(page, "/api/auth/session")).user.id === alice.user.id).toBe(true);
    const privateDraft = new URL(`/api/recipe-drafts/${bobDraftId}`, origin).toString();
    expect((await other.request.get(privateDraft)).status()).toBe(401);
    const publishedFork = await read<{ title: string }>(other, `/api/recipes/${adaptation.recipe_version_id}`);
    expect(publishedFork.title).toBe("Fictional visitor adaptation");

    await tryDemo.focus();
    await expect(tryDemo).toBeFocused();
    await tryDemo.press("Enter");
    await expect(other).toHaveURL("/sign-in");
    const restart = other.getByRole("button", { name: "Start the demo", exact: true });
    await expect(restart).toBeEnabled();
    await restart.press("Enter");
    await expect(other).toHaveURL("/recipes");
    await expect(other.getByLabel(/Account menu for/)).toBeVisible();
    const fresh = await read<Member>(other, "/api/auth/session");
    expect(fresh.temporary).toBe(true);
    expect([alice.user.id, bob.user.id].includes(fresh.user.id)).toBe(false);
    expect((await other.request.get(privateDraft)).status()).toBe(404);
    await other.goto(revised.location);
    await expect(save).toHaveAttribute("aria-pressed", "false");
    await expect(actionsPanel.getByRole("button", { name: "Rate recipe", exact: true })).toBeVisible();

    await staleTab.getByLabel(/Account menu for/).click();
    await staleTab.getByRole("button", { name: "Sign out", exact: true }).click();
    await expect(staleTab.getByRole("alert", { name: /session expired|demo/i })).toBeVisible();
    expect((await read<Member>(other, "/api/auth/session")).user.id === fresh.user.id).toBe(true);
  } finally {
    await otherContext.close();
  }
});
