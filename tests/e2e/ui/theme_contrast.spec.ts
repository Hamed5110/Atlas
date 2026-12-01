import { test, expect } from "../fixtures/auth";

// Replaces the legacy "#theme-toggle / body.dark" check: atlas-next ships six color themes.
// Each theme is applied in the page only (nothing is saved) and its text colors are measured.
const PAIRS = [
  ["--color-foreground", "--color-background"],
  ["--color-card-foreground", "--color-card"],
  ["--color-muted-foreground", "--color-card"],
  ["--color-muted-foreground", "--color-background"],
  ["--color-primary-foreground", "--color-primary"],
  ["--color-sidebar-foreground", "--color-sidebar"],
];

test("every color theme keeps text readable (WCAG AA 4.5:1)", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("app-shell")).toBeVisible();

  const results = await page.evaluate((pairs) => {
    const themes = new Set<string>();
    for (const sheet of Array.from(document.styleSheets)) {
      let rules: CSSRuleList;
      try {
        rules = sheet.cssRules;
      } catch {
        continue;
      }
      for (const rule of Array.from(rules)) {
        const match = /\[data-theme="([a-z0-9-]+)"\]/.exec((rule as CSSStyleRule).selectorText ?? "");
        if (match) themes.add(match[1]);
      }
    }

    const probe = document.createElement("span");
    document.body.appendChild(probe);
    const ctx = document.createElement("canvas").getContext("2d", { willReadFrequently: true })!;
    const rgb = (variable: string): number[] => {
      probe.style.color = `var(${variable})`;
      ctx.clearRect(0, 0, 1, 1);
      ctx.fillStyle = getComputedStyle(probe).color;
      ctx.fillRect(0, 0, 1, 1);
      return Array.from(ctx.getImageData(0, 0, 1, 1).data.slice(0, 3));
    };
    const luminance = ([r, g, b]: number[]) => {
      const lin = (c: number) => {
        const s = c / 255;
        return s <= 0.03928 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
      };
      return 0.2126 * lin(r) + 0.7152 * lin(g) + 0.0722 * lin(b);
    };
    const ratio = (fg: number[], bg: number[]) => {
      const [hi, lo] = [luminance(fg), luminance(bg)].sort((x, y) => y - x);
      return (hi + 0.05) / (lo + 0.05);
    };

    const root = document.documentElement;
    const original = root.dataset.theme;
    const out: Array<{ theme: string; pair: string; ratio: number }> = [];
    for (const theme of themes) {
      root.dataset.theme = theme;
      for (const [fg, bg] of pairs) {
        out.push({ theme, pair: `${fg} on ${bg}`, ratio: Math.round(ratio(rgb(fg), rgb(bg)) * 100) / 100 });
      }
    }
    if (original) root.dataset.theme = original;
    probe.remove();
    return out;
  }, PAIRS);

  expect(new Set(results.map((r) => r.theme)).size).toBeGreaterThanOrEqual(6);
  const failing = results.filter((r) => r.ratio < 4.5);
  expect(failing, JSON.stringify(failing, null, 2)).toEqual([]);
});
