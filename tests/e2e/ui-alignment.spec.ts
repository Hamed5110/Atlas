import { expect, test } from "@playwright/test";
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { signIn } from "./helpers";

/**
 * UI alignment / spacing screenshots — desktop + narrow viewport.
 * Writes report to tests/reports/ui_alignment.md (via fixture afterAll).
 */
const SCREENS: { name: string; path: string; testId?: string }[] = [
  { name: "login", path: "/login/", testId: "login-form" },
  { name: "dashboard", path: "/dashboard/", testId: "app-main" },
  { name: "employees", path: "/employees/", testId: "app-main" },
  { name: "time-tracking", path: "/time-tracking/", testId: "time-tracking-page" },
  { name: "reports", path: "/reports/", testId: "reports-page" },
  { name: "settings", path: "/settings/", testId: "app-main" },
  { name: "backups", path: "/backups/", testId: "app-main" },
];

const results: { name: string; viewport: string; ok: boolean; detail: string }[] = [];

async function assertNoOverlapClip(page: import("@playwright/test").Page, label: string) {
  const issues = await page.evaluate(() => {
    const out: string[] = [];
    const main =
      (document.querySelector('[data-testid="app-main"]') as HTMLElement | null) ||
      (document.querySelector('[data-testid="login-form"]') as HTMLElement | null) ||
      document.body;
    const scrollW = main.scrollWidth;
    const clientW = main.clientWidth || document.documentElement.clientWidth;
    if (scrollW > clientW + 32) {
      out.push(`page-h-scroll:${scrollW - clientW}px`);
    }
    for (const sel of ['[data-testid="nav-open"]', '[data-testid="login-form"]']) {
      const el = document.querySelector(sel);
      if (!el) continue;
      const r = el.getBoundingClientRect();
      const vw = document.documentElement.clientWidth;
      if (r.width > 2 && (r.left < -8 || r.right > vw + 8)) {
        out.push(`chrome-clip:${sel}`);
      }
    }
    return out;
  });
  results.push({
    name: label,
    viewport: `${page.viewportSize()?.width}x${page.viewportSize()?.height}`,
    ok: issues.length === 0,
    detail: issues.length ? issues.join(",") : "aligned",
  });
  expect(issues, `${label} overlap/clip`).toEqual([]);
}

test.describe("UI alignment @visual", () => {
  test.afterAll(() => {
    const root = join(__dirname, "..", "reports");
    mkdirSync(root, { recursive: true });
    const shotDir = join(root, "ui_screenshots");
    mkdirSync(shotDir, { recursive: true });
    const fail = results.filter((r) => !r.ok);
    const lines = [
      "# UI alignment",
      "",
      `**Verdict:** ${fail.length ? "RED" : "GREEN"}`,
      "",
      "| Screen | Viewport | Result | Detail |",
      "|--------|----------|--------|--------|",
      ...results.map(
        (r) =>
          `| ${r.name} | ${r.viewport} | ${r.ok ? "PASS" : "FAIL"} | ${r.detail.replace(/\|/g, "/")} |`
      ),
      "",
    ];
    writeFileSync(join(root, "ui_alignment.md"), lines.join("\n"), "utf8");
  });

  for (const screen of SCREENS) {
      test(`desktop ${screen.name}`, async ({ page }) => {
      await page.setViewportSize({ width: 1440, height: 900 });
      if (screen.name === "login") {
        await page.goto("/login/", { waitUntil: "domcontentloaded" });
        await page.evaluate(() => {
          sessionStorage.clear();
          localStorage.clear();
        });
        await page.goto("/login/", { waitUntil: "domcontentloaded" });
      } else {
        await signIn(page);
        await page.goto(screen.path, { waitUntil: "domcontentloaded" });
      }
      if (screen.testId) {
        await expect(page.getByTestId(screen.testId)).toBeVisible({ timeout: 30_000 });
      }
      const shot = join(__dirname, "..", "reports", "ui_screenshots", `${screen.name}-desktop.png`);
      mkdirSync(join(__dirname, "..", "reports", "ui_screenshots"), { recursive: true });
      await page.screenshot({ path: shot, fullPage: true });
      await assertNoOverlapClip(page, `${screen.name}-desktop`);
    });

    test(`narrow ${screen.name}`, async ({ page }) => {
      await page.setViewportSize({ width: 390, height: 844 });
      if (screen.name === "login") {
        await page.goto("/login/", { waitUntil: "domcontentloaded" });
        await page.evaluate(() => {
          sessionStorage.clear();
          localStorage.clear();
        });
        await page.goto("/login/", { waitUntil: "domcontentloaded" });
      } else {
        await signIn(page);
        await page.goto(screen.path, { waitUntil: "domcontentloaded" });
      }
      if (screen.testId) {
        await expect(page.getByTestId(screen.testId)).toBeVisible({ timeout: 30_000 });
      }
      const shot = join(__dirname, "..", "reports", "ui_screenshots", `${screen.name}-narrow.png`);
      mkdirSync(join(__dirname, "..", "reports", "ui_screenshots"), { recursive: true });
      await page.screenshot({ path: shot, fullPage: true });
      await assertNoOverlapClip(page, `${screen.name}-narrow`);
    });  }
});
