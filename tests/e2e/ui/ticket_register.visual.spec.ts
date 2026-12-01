import { test, expect } from "../fixtures/auth";
import { DEFAULT_THEME, FIXED_NOW, fixtureTicket, pinAppearance } from "./stable";

// Replaces the legacy ".ticket-board" kanban check: atlas-next shows the register as a two-column card grid.
test("allocation ticket register cards line up in two columns", async ({ page }) => {
  await page.clock.setFixedTime(FIXED_NOW);
  await pinAppearance(page);
  await page.route(/\/v1\/tickets\?limit=500&/, (route) => route.fulfill({ json: [1, 2, 3, 4].map(fixtureTicket) }));
  await page.setViewportSize({ width: 1920, height: 1080 });
  await page.goto("/allocation");
  await expect(page.locator("html")).toHaveAttribute("data-theme", DEFAULT_THEME);

  const cards = page.getByTestId("ticket-card");
  await expect(cards).toHaveCount(4);
  const [a, b, c, d] = await Promise.all([0, 1, 2, 3].map(async (i) => (await cards.nth(i).boundingBox())!));
  // Rows share a top edge, columns share a left edge, and every card has the same width.
  expect(Math.abs(a.y - b.y)).toBeLessThan(1);
  expect(Math.abs(c.y - d.y)).toBeLessThan(1);
  expect(Math.abs(a.x - c.x)).toBeLessThan(1);
  expect(Math.abs(b.x - d.x)).toBeLessThan(1);
  expect(b.x).toBeGreaterThan(a.x + a.width - 1);
  for (const box of [b, c, d]) expect(Math.abs(box.width - a.width)).toBeLessThan(1);

  await expect(page.getByTestId("ticket-register")).toHaveScreenshot("ticket-register.png", {
    maxDiffPixelRatio: 0.01,
    animations: "disabled",
  });
});
