import { test, expect } from "../fixtures/auth";
import { DEFAULT_THEME, FIXED_NOW, FIXTURE_COMPANY, mockDashboardData, pinAppearance } from "./stable";

const viewports = [
  { name: "desktop", width: 1920, height: 1080 },
  { name: "laptop", width: 1366, height: 768 },
] as const;

for (const viewport of viewports) {
  test(`dashboard layout ${viewport.name}`, async ({ page }) => {
    await page.clock.setFixedTime(FIXED_NOW);
    await pinAppearance(page);
    await mockDashboardData(page);
    await page.setViewportSize({ width: viewport.width, height: viewport.height });
    await page.goto("/");
    await expect(page.getByTestId("app-shell")).toBeVisible();
    await expect(page.locator("h1").first()).toHaveText("Dashboard");
    await expect(page.locator("html")).toHaveAttribute("data-theme", DEFAULT_THEME);
    await expect(page.getByText("Fixture Employee 6")).toBeVisible();
    await expect(page.getByText(FIXTURE_COMPANY).first()).toBeVisible();
    await expect(page).toHaveScreenshot(`dashboard-${viewport.name}.png`, {
      maxDiffPixelRatio: 0.01,
      animations: "disabled",
    });
  });
}
