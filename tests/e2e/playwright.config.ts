import { defineConfig, devices } from "@playwright/test";
import fs from "fs";
import path from "path";

const skipWebServer = !!process.env.PLAYWRIGHT_SKIP_WEBSERVER || !process.env.CI;
const isCi = !!process.env.CI;
const repoRoot = path.resolve(__dirname, "../..");
const authFile = path.join(__dirname, "auth.json");

/** Cross-platform API boot — NEVER invent a second SQLite database. */
function webServerCommand(): string {
  if (process.env.PLAYWRIGHT_WEBSERVER_COMMAND) {
    return process.env.PLAYWRIGHT_WEBSERVER_COMMAND;
  }
  if (isCi || process.platform !== "win32") {
    return "python -m uvicorn airfare_management.api.main:app --host 127.0.0.1 --port 3389";
  }
  return "powershell -NoProfile -ExecutionPolicy Bypass -File .\\start-service.ps1";
}

const webServerEnv: Record<string, string> = {
  ...process.env,
  PYTHONPATH: path.join(repoRoot, "src"),
  AIRFARE_ENVIRONMENT: process.env.AIRFARE_ENVIRONMENT || "test",
};
// Require explicit MSSQL URL from environment/.env — never invent a second database.
if (process.env.AIRFARE_DATABASE_URL) {
  webServerEnv.AIRFARE_DATABASE_URL = process.env.AIRFARE_DATABASE_URL;
}
if (process.env.AIRFARE_JWT_SECRET) {
  webServerEnv.AIRFARE_JWT_SECRET = process.env.AIRFARE_JWT_SECRET;
}

export default defineConfig({
  testDir: ".",
  fullyParallel: false,
  forbidOnly: isCi,
  retries: isCi ? 1 : 0,
  workers: 1,
  globalSetup: require.resolve("./global-setup.ts"),
  reporter: isCi
    ? [["list"], ["html", { open: "never" }], ["github"]]
    : [["list"], ["html", { open: "never" }]],
  snapshotPathTemplate: "{testDir}/{testFilePath}-snapshots/{arg}{ext}",
  use: {
    baseURL: "http://127.0.0.1:3389",
    trace: "on-first-retry",
    screenshot: "only-on-failure",
    video: "retain-on-failure",
    // Prefer per-test signIn; only attach storageState when file exists
    ...(fs.existsSync(authFile) ? { storageState: authFile } : {}),
  },
  projects: [
    {
      name: "chromium",
      use: { ...devices["Desktop Chrome"] },
      testIgnore: isCi ? ["**/ui/**/*.visual.spec.ts"] : undefined,
    },
  ],
  webServer: skipWebServer
    ? undefined
    : {
        command: webServerCommand(),
        cwd: repoRoot,
        url: "http://127.0.0.1:3389/health/live",
        reuseExistingServer: !isCi,
        timeout: 180_000,
        env: webServerEnv,
      },
});
