import { test, expect } from "../fixtures/auth";

test("loan detail panel renders chart area", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-loans").click();
  await expect(page.locator("h1").first()).toHaveText("Loans");
  const firstRow = page.locator("table tbody tr, .loan-row").first();
  if (await firstRow.count()) {
    await firstRow.click();
  }
  await expect(page.locator(".loan-detail, .detail-panel, canvas, svg").first()).toBeVisible();
  await expect(page).toHaveScreenshot("loan-detail.png", { maxDiffPixelRatio: 0.01 });
});
