import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "@playwright/test";

test("the public timeline works on a phone without sending or storing activity", async ({
  page,
  context,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const requests: string[] = [];
  page.on("request", (request) => {
    requests.push(`${request.method()} ${request.url()}`);
  });
  await page.goto("/recommenders");
  await expect(page).toHaveURL("/recommenders");

  await expect(page.getByRole("radio")).toHaveCount(3);
  const selectedCook = page.getByRole("radio", { checked: true });
  const originalCook = await selectedCook.inputValue();
  await selectedCook.press("ArrowRight");
  await expect(selectedCook).not.toHaveValue(originalCook);

  const rankings = page.getByRole("article").getByRole("list");
  const before = await rankings.allTextContents();
  expect(before).toHaveLength(4);
  await page.getByRole("button", { name: "Next", exact: true }).press("Enter");
  await expect(rankings).toHaveCount(4);
  await expect(rankings).not.toHaveText(before);

  const history = page.getByRole("button", { name: /^History/ });
  await history.press("Enter");
  const dialog = page.getByRole("dialog", { name: /history/i });
  await expect(dialog.getByRole("listitem")).toHaveCount(1);
  await page.keyboard.press("Escape");
  await expect(history).toBeFocused();

  expect(
    await page.evaluate(
      () =>
        document.documentElement.scrollWidth <=
        document.documentElement.clientWidth,
    ),
  ).toBe(true);
  // Inspect the final colors after newly ranked recipes finish fading in.
  await page.evaluate(async () => {
    await Promise.all(document.getAnimations().map((animation) => animation.finished));
  });
  const results = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
    .analyze();
  expect(results.violations).toEqual([]);

  await page.getByRole("button", { name: "Results", exact: true }).click();
  await expect(page.getByText(/^Final save ranked #/)).toHaveCount(4);
  await page.getByRole("button", { name: "Restart" }).click();
  await expect(page.getByRole("button", { name: "History (0)" })).toBeVisible();
  expect(requests).toEqual([`GET ${page.url()}`]);
  expect(await context.storageState()).toEqual({ cookies: [], origins: [] });
  expect(await page.evaluate(() => sessionStorage.length)).toBe(0);
});
