import type { Page } from "@playwright/test";

/** Screenshots compare layout, not live data: the clock, theme, language and data below are fixed. */
export const FIXED_NOW = new Date("2026-10-24T09:00:00+03:00");
export const DEFAULT_THEME = "atlas-sapphire";

export const FIXTURE_COMPANY = "Fixture Company";

/** Default theme, English, a fixed brand and no chart animation, whatever the signed-in user chose (nothing is saved). */
export async function pinAppearance(page: Page): Promise<void> {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.route(/\/v1\/companies(\?.*)?$/, (route) =>
    route.fulfill({
      json: [{ id: "00000000-0000-4000-a000-000000000001", code: "FX", name: FIXTURE_COMPANY, active: true, has_logo: false, logo_url: null }],
    })
  );
  await page.addInitScript((theme) => {
    try {
      localStorage.setItem("atlas.locale", "en");
      localStorage.setItem("atlas.theme", theme);
    } catch {
      /* storage disabled */
    }
  }, DEFAULT_THEME);
  await page.route(/\/v1\/preferences\/effective(\?.*)?$/, async (route) => {
    const response = await route.fetch();
    const live = response.ok() ? await response.json() : {};
    await route.fulfill({ json: { ...live, "ui.theme": DEFAULT_THEME, "ui.locale": "en" } });
  });
}

const NAMES = ["Fixture Employee 1", "Fixture Employee 2", "Fixture Employee 3", "Fixture Employee 4", "Fixture Employee 5", "Fixture Employee 6"];
const ROUTES = ["DXB", "COK", "BOM", "KHI", "MNL", "CAI"];
const STATUSES = ["approved", "paid", "submitted", "approved", "paid", "draft"];

export function fixtureTicket(n: number): Record<string, unknown> {
  const nn = String(n).padStart(2, "0");
  return {
    id: `00000000-0000-4000-8000-0000000000${nn}`,
    employee_id: `00000000-0000-4000-9000-0000000000${nn}`,
    employee_name: NAMES[(n - 1) % NAMES.length],
    employee_code: `FX-${n}`,
    ticket_number: 100 + n,
    ticket_code: `T-0001${nn}`,
    travel_date: `2026-11-${nn}`,
    origin_code: "BAH",
    destination_code: ROUTES[(n - 1) % ROUTES.length],
    ticket_cost: "250.000",
    entitlement: "200.000",
    company_paid: "200.000",
    excess_cost: "50.000",
    excess_amount: "50.000",
    excess_handling: "SELF_PAID",
    status: STATUSES[(n - 1) % STATUSES.length],
    notes: "",
    leave_start_date: `2026-11-${nn}`,
    leave_end_date: `2026-11-${String(n + 14).padStart(2, "0")}`,
    tenure_months: 12,
    version: 1,
    loan_id: null,
  };
}

/** Fixed KPI, forecast and recent-ticket data for the dashboard. */
export async function mockDashboardData(page: Page): Promise<void> {
  await page.route(/\/v1\/dashboard(\?.*)?$/, (route) =>
    route.fulfill({ json: { employees: 216, open_tickets: 4, active_loans: 21, outstanding_loans: "5539.150" } })
  );
  await page.route(/\/v1\/ai\/forecasts\/budget(\?.*)?$/, (route) =>
    route.fulfill({
      json: {
        months: 12,
        method: "fixture",
        forecast: Array.from({ length: 12 }, (_, month) => {
          const amount = 200 + (month % 4) * 15;
          return { month, amount, low: amount - 20, high: amount + 20 };
        }),
      },
    })
  );
  await page.route(/\/v1\/tickets\?limit=6&/, (route) =>
    route.fulfill({ json: [1, 2, 3, 4, 5, 6].map(fixtureTicket) })
  );
}
