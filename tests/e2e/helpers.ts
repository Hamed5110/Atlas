import { expect, type Page } from "@playwright/test";
import { readFileSync, existsSync } from "node:fs";
import { join } from "node:path";

const username = process.env.ATLAS_E2E_USERNAME || "admin";
const password = process.env.ATLAS_E2E_PASSWORD || "";
const authSeedPath =
  process.env.ATLAS_E2E_AUTH_SEED ||
  join(__dirname, ".auth.json");

/** Fresh session written by global-setup on every run (storageState auth.json). */
function loadGlobalSetupSession(): Record<string, unknown> | null {
  const statePath = join(__dirname, "auth.json");
  if (!existsSync(statePath)) return null;
  try {
    const state = JSON.parse(readFileSync(statePath, "utf8")) as {
      origins?: { sessionStorage?: { name: string; value: string }[] }[];
    };
    const entry = state.origins?.[0]?.sessionStorage?.find((item) => item.name === "atlas.hcm.session");
    return entry ? (JSON.parse(entry.value) as Record<string, unknown>) : null;
  } catch {
    return null;
  }
}

function loadAuthSeed(): Record<string, unknown> | null {
  const fresh = loadGlobalSetupSession();
  if (fresh?.access_token) return fresh;
  if (!existsSync(authSeedPath)) return null;
  try {
    return JSON.parse(readFileSync(authSeedPath, "utf8")) as Record<string, unknown>;
  } catch {
    return null;
  }
}

/** Shared login helper for atlas-next static export served by FastAPI. */
export async function signIn(page: Page): Promise<void> {
  const seed = loadAuthSeed();
  if (seed?.access_token) {
    await page.goto("/login/", { waitUntil: "domcontentloaded" });
    await page.evaluate((session) => {
      sessionStorage.setItem("atlas.hcm.session", JSON.stringify(session));
    }, seed);
    await page.goto("/dashboard/", { waitUntil: "domcontentloaded" });
    // app-main is always in the shell (sidebar may be hidden on narrow).
    await expect(page.getByTestId("app-main")).toBeVisible({ timeout: 30_000 });
    if (/login/i.test(page.url())) {
      throw new Error("Auth seed rejected — re-run: python C:\\HCM Airfare\\tests\\write_e2e_auth_seed.py");
    }
    return;
  }

  if (!password) {
    throw new Error(
      "Set ATLAS_E2E_PASSWORD or run: python C:\\HCM Airfare\\tests\\write_e2e_auth_seed.py"
    );
  }

  await page.goto("/login/", { waitUntil: "domcontentloaded" });
  if (page.url().includes("/dashboard")) return;

  await expect(page.getByTestId("login-form")).toBeVisible();
  await page.getByTestId("input-username").fill(username);
  await page.getByTestId("input-password").fill(password);
  await page.getByTestId("btn-sign-in").click();
  await expect(page.getByTestId("app-main")).toBeVisible({ timeout: 30_000 });
}
