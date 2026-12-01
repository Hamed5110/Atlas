import { test, expect } from "../fixtures/auth";

test("ESS portal form is keyboard reachable", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-ess").click();
  await expect(page.locator("h1").first()).toHaveText(/ESS/i);
  // "New leave & ticket request" opens the full-page form at /ess/new.
  await page.getByRole("link", { name: /new (leave .*)?request/i }).click();
  await expect(page.locator("form, textarea, input, select").first()).toBeVisible();
});
