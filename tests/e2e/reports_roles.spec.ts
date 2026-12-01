import { test, expect } from "./fixtures/auth";

test("reports: each report opens on its own screen with layouts, sub-totals, export and saved layout", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-reports").click();
  await page.getByTestId("report-tile-ticket-register").click();
  await expect(page).toHaveURL(/\/reports\/\?report=ticket-register/);
  await expect(page.getByTestId("report-breadcrumb")).toContainText("Ticket Register");
  await expect(page.getByTestId("reports-catalog")).toHaveCount(0);
  await expect(page.getByTestId("report-designer")).toHaveCount(0);
  await expect(page.getByTestId("report-open-new-tab")).toHaveAttribute("target", "_blank");
  const viewer = page.getByTestId("report-viewer");
  await expect(viewer.getByTestId("report-th-0")).toBeVisible({ timeout: 30_000 });

  await expect(page.getByTestId("report-document-header")).toContainText("Ticket Register");
  await expect(page.getByTestId("report-row-count")).toContainText("Generated");
  await expect(page.getByTestId("report-totals-row")).toContainText("Total");
  await expect(page.getByTestId("report-print")).toBeEnabled();

  await page.getByTestId("view-layout-grouped").click();
  await expect(page.getByTestId("view-group-by")).toBeVisible();
  const groups = page.getByTestId("report-group-row");
  await expect(groups.first()).toBeVisible();
  expect(await page.getByTestId("report-subtotal-row").count()).toBeGreaterThan(0);
  const toggle = groups.first().getByRole("button");
  const before = await toggle.getAttribute("aria-expanded");
  await toggle.click();
  await expect(toggle).not.toHaveAttribute("aria-expanded", before ?? "");

  await page.getByTestId("view-layout-summary").click();
  await expect(page.getByTestId("report-th-1")).toHaveText("Records");

  const exported = page.waitForResponse(
    (r) => r.url().includes("/reports/export/ticket-register.pdf") && r.url().includes("view_layout=summary"),
  );
  await page.getByTestId("report-export-pdf").click();
  expect((await exported).status()).toBe(200);

  const saved = page.waitForResponse((r) => r.url().includes("/preferences/me") && r.request().method() === "PUT");
  await page.getByTestId("view-save").click();
  expect((await saved).status()).toBe(200);
  await expect(page.getByTestId("view-save")).toHaveText("Layout saved");

  await page.reload();
  await expect(page.getByTestId("report-screen-header")).toContainText("Ticket Register", { timeout: 30_000 });
  await expect(page.getByTestId("view-layout-summary")).toHaveAttribute("aria-pressed", "true", { timeout: 30_000 });

  // Restore the default layout for the admin account.
  await page.getByTestId("view-layout-standard").click();
  const restored = page.waitForResponse((r) => r.url().includes("/preferences/me") && r.request().method() === "PUT");
  await page.getByTestId("view-save").click();
  expect((await restored).status()).toBe(200);

  await page.getByTestId("report-switcher").selectOption("loan-outstanding");
  await expect(page).toHaveURL(/\?report=loan-outstanding/);
  await expect(page.getByTestId("report-screen-header")).toContainText("Loan");
  await page.getByTestId("report-back").click();
  await expect(page.getByTestId("reports-catalog")).toBeVisible();
});

test("roles: Roles & Permissions screen shows built-in roles and the permission matrix", async ({ page }) => {
  await page.goto("/");
  await page.getByTestId("nav-roles").click();
  await expect(page.getByTestId("roles-page")).toBeVisible({ timeout: 30_000 });
  await expect(page.getByTestId("role-card-SYSTEM_ADMIN")).toBeVisible();
  await expect(page.getByTestId("permission-matrix")).toBeVisible();
  await page.getByTestId("button-new-role").click();
  await expect(page.getByTestId("input-role-name")).toBeVisible();
  await expect(page.getByTestId("button-save-role")).toBeDisabled();
});

test("airfare Allocation report uses As of and Allocation snapshot columns", async ({ page }) => {
  const year = new Date().getFullYear();
  await page.goto("/reports/?report=airfare-payable-summary");
  await expect(page.getByTestId("report-screen-header")).toContainText("Airfare Allocation", { timeout: 30_000 });
  await expect(page.getByTestId("allocation-report-banner")).toContainText("Calculate entitlement");
  await expect(page.getByTestId("payable-period-hint")).toContainText("Opening days");
  await expect(page.getByTestId("payable-as-of")).toBeVisible();

  const viewer = page.getByTestId("report-viewer");
  await expect(viewer.getByText("Opening Days", { exact: true })).toBeVisible({ timeout: 60_000 });
  await expect(viewer.getByText("Opening Amount", { exact: true })).toBeVisible();
  await expect(viewer.getByText("Balance Days", { exact: true })).toBeVisible();
  await expect(viewer.getByText("Closing Balance", { exact: true })).toBeVisible();
  await expect(viewer.getByText("Lapsed / Adjusted", { exact: true })).toHaveCount(0);

  const yearEnd = page.waitForResponse(
    (r) =>
      r.url().includes("/reports/detail/airfare-payable-summary") &&
      r.url().includes(`date_to=${year}-12-31`),
    { timeout: 60_000 },
  );
  await page.getByTestId("payable-asof-year_end").click();
  expect((await yearEnd).status()).toBe(200);
  await expect(page.getByTestId("payable-as-of")).toHaveValue(`${year}-12-31`);
});
