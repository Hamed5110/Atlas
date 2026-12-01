import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

/**
 * Online UI E2E — Time Tracking shift assign (multi) + edit dialog wiring.
 * Requires API on :3389 and auth seed / password.
 */
test.describe("Time Tracking assign + edit", () => {
  test("Shifts tab opens big-screen assign and edit dialogs", async ({ page }) => {
    await signIn(page);
    await page.goto("/time-tracking/", { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("time-tracking-page")).toBeVisible({ timeout: 30_000 });

    await page.getByRole("button", { name: "Shifts" }).click();
    await expect(page.getByTestId("tt-assignments-card")).toBeVisible({ timeout: 20_000 });

    const assignBtn = page.getByTestId("tt-assign-open");
    await expect(assignBtn).toBeVisible();
    const disabled = await assignBtn.isDisabled();
    if (disabled) {
      test.skip(true, "No active shifts — create a shift first");
    }

    await assignBtn.click();
    await expect(page.getByTestId("tt-assign-multi")).toBeVisible();
    await expect(page.getByTestId("tt-assign-count")).toBeVisible();
    await expect(page.getByTestId("tt-assign-search")).toBeVisible();
    await expect(page.getByTestId("tt-assign-save")).toBeVisible();
    await page.keyboard.press("Escape");

    const editBtn = page.locator("[data-testid^='tt-assignment-edit-']").first();
    if (await editBtn.count()) {
      await editBtn.click();
      await expect(page.getByTestId("tt-edit-assign")).toBeVisible();
      await expect(page.getByTestId("tt-edit-assign-employee")).toBeVisible();
      await expect(page.getByTestId("tt-edit-assign-shift")).toBeVisible();
      await expect(page.getByTestId("tt-edit-assign-save")).toBeVisible();
      await page.keyboard.press("Escape");
    }
  });
});
