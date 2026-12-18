import { expect, test } from "@playwright/test";

const cake = "29454eba-3a4e-5380-b48c-c49dc3697b17";
const pecanCake = "1494c532-7bec-5208-8bf7-e5f48057697b";

for (const width of [1280, 375]) {
  test(`visitors can explore an exact cake comparison at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 780 });
    const reads: string[] = [];
    page.on("request", (request) => {
      if (new URL(request.url()).pathname.endsWith("/substitutions")) {
        reads.push(request.method());
      }
    });
    await page.goto(`/recipes/${cake}`);
    const ingredients = page.getByRole("region", { name: "Ingredients" });
    const trigger = ingredients.getByRole("button", { name: "Explore swaps" });
    const checkbox = ingredients.getByRole("checkbox", { name: /white sugar/i });
    await checkbox.check();
    await trigger.focus();
    const position = await page.evaluate(() => window.scrollY);
    expect(reads).toEqual([]);
    await page.keyboard.press("Enter");
    const panel = page.getByRole("dialog", { name: "Explore swaps" });
    const close = panel.getByRole("button", { name: "Close swaps" });
    await expect(close).toBeFocused();
    await expect(panel).toContainText("white sugar from 180 g to 140 g");
    await expect(panel).toContainText("100 g of walnuts for 100 g of pecans");
    const compare = panel.getByRole("link", { name: "Compare versions" });
    await expect(compare).toHaveAttribute(
      "href",
      `/recipes/${pecanCake}/compare?base_version_id=${cake}`,
    );
    expect(await panel.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
    await page.keyboard.press("Shift+Tab");
    await expect(compare).toBeFocused();
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await expect(checkbox).toBeChecked();
    await expect(page.getByRole("tab", { name: "Recipe", exact: true }))
      .toHaveAttribute("aria-selected", "true");
    expect(await page.evaluate(() => window.scrollY)).toBe(position);
    await trigger.click();
    await compare.click();
    await expect(page.getByRole("heading", { name: "Lower-Sugar Pecan Carrot Cake", level: 1 }))
      .toBeVisible();
    expect(reads).toEqual(["GET"]);
  });
}
