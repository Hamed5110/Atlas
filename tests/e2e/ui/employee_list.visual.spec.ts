import { test, expect } from "../fixtures/auth";

test("employee table layout", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-employee-master").click();
  await expect(page.locator("h1").first()).toHaveText("Employees");
  await expect(page.locator("table tbody tr").first()).toBeVisible();
  await expect(page).toHaveScreenshot("employee-list.png", { maxDiffPixelRatio: 0.02 });
});
