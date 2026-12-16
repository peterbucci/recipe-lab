import { expect, test } from "@playwright/test";

import { activateWithKeyboard } from "../smoke/home-support";

test("visitors can explore recommenders before starting the demo and return", async ({
  page,
}) => {
  await page.goto("/recipes");
  const explore = page
    .getByRole("main")
    .getByRole("link", { name: "Explore Recommenders" });
  await expect(explore).toHaveAttribute("href", "/recommenders");
  await expect(
    page.getByRole("contentinfo").getByRole("link", { name: "Explore Recommenders" }),
  ).toHaveAttribute("href", "/recommenders");
  await activateWithKeyboard(page, explore);
  await expect(page).toHaveURL("/recommenders");

  await page.getByRole("link", { name: "Back to recipes" }).click();
  await expect(page).toHaveURL("/recipes");
  await expect(explore).toBeVisible();
});
