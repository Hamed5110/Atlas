import { test, expect } from "./fixtures/auth";

// Read-only against the live database: fills the form and checks the logic, never submits a valid request.
test("ESS: new request is a full page with leave days, return ticket dates and checks", async ({ page }) => {
  await page.goto("/ess/");
  await expect(page.getByTestId("ess-page")).toBeVisible();
  await expect(page.locator(".page-stack")).toHaveClass(/max-w-none/);
  await expect(page.getByTestId("ess-notify-employee")).toBeChecked();

  await page.getByTestId("ess-new").click();
  await expect(page).toHaveURL(/\/ess\/new\/?$/);
  await expect(page.getByTestId("ess-new-page")).toBeVisible();
  await expect(page.locator("[role=dialog]")).toHaveCount(0);
  await expect(page.locator(".page-stack")).toHaveClass(/max-w-none/);

  await page.getByTestId("ess-leave-from").fill("2026-12-01");
  await page.getByTestId("ess-leave-to").fill("2026-12-30");
  await expect(page.getByTestId("ess-leave-days")).toContainText("Leave days: 30");
  await expect(page.getByTestId("ess-travel-date")).toHaveValue("2026-12-01");
  await expect(page.getByTestId("ess-return-date")).toHaveValue("2026-12-30");

  await page.getByTestId("ess-duration-14").click();
  await expect(page.getByTestId("ess-leave-to")).toHaveValue("2026-12-14");
  await expect(page.getByTestId("ess-return-date")).toHaveValue("2026-12-14");
  await expect(page.getByTestId("ess-leave-days")).toContainText("Leave days: 14");

  await page.getByTestId("ess-return-date").fill("2026-12-20");
  await expect(page.getByTestId("ess-checks")).toContainText("Return flight lands after the leave ends");

  await page.getByTestId("ess-trip-one-way").click();
  await expect(page.getByTestId("ess-return-date")).toHaveCount(0);
  await expect(page.getByTestId("ess-notify-approver")).toBeChecked();

  const posted: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && r.url().includes("/ess/requests")) posted.push(r.url());
  });
  await page.getByTestId("ess-submit").click();
  await expect(page.getByRole("alert").filter({ hasText: "Choose the employee." }).first()).toBeVisible();
  await expect(page.getByTestId("ess-checks")).toContainText("Choose the employee.");
  expect(posted).toHaveLength(0);

  await page.getByTestId("ess-back").click();
  await expect(page.getByTestId("ess-page")).toBeVisible();
});

test("Allocation: ?ess= link explains an unknown request instead of failing", async ({ page }) => {
  await page.goto("/allocation/?ess=00000000-0000-0000-0000-000000000000");
  const banner = page.getByTestId("ess-allocation-banner");
  await expect(banner).toBeVisible();
  await expect(banner).toContainText("ESS request not found", { timeout: 20_000 });
  await expect(banner.getByRole("link", { name: "Back to ESS requests" })).toBeVisible();
});
