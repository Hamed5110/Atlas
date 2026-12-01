import { test, expect } from "../fixtures/auth";

const breakpoints = [
  { name: "mobile", width: 375, height: 812 },
  { name: "tablet", width: 768, height: 1024 },
  { name: "laptop", width: 1024, height: 768 },
  { name: "desktop", width: 1920, height: 1080 },
] as const;

for (const bp of breakpoints) {
  test(`shell adapts at ${bp.name}`, async ({ page }) => {
    await page.setViewportSize({ width: bp.width, height: bp.height });
    await page.goto("/");
    await expect(page.getByTestId("app-shell")).toBeVisible();
    if (bp.width < 768) {
      // atlas-next collapses the sidebar behind a Menu button below the lg breakpoint.
      await expect(page.getByTestId("nav-open")).toBeVisible();
    }
    await expect(page.locator("main, .main, #main-content").first()).toBeVisible();
  });
}
