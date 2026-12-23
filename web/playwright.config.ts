import { defineConfig, devices } from "@playwright/test";
import { PORT, TOKEN } from "./e2e/settings";

// An installed Chromium other than the one this Playwright version downloads.
const executablePath = process.env.ODT_E2E_CHROMIUM;

export default defineConfig({
  testDir: "./e2e",
  // One server, one story: the steps build on each other.
  workers: 1,
  // Room for a loaded machine: each wait is still for one thing to happen.
  timeout: 120_000,
  expect: { timeout: 15_000 },
  forbidOnly: Boolean(process.env.CI),
  reporter: "list",
  use: {
    ...devices["Desktop Chrome"],
    viewport: { width: 1440, height: 900 },
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "retain-on-failure",
    launchOptions: executablePath ? { executablePath } : {},
  },
  webServer: {
    command: "uv run --locked --project .. python ../scripts/e2e_server.py",
    url: `http://127.0.0.1:${PORT}/login`,
    env: { ODT_E2E_PORT: String(PORT), ODT_E2E_TOKEN: TOKEN },
    reuseExistingServer: false,
    gracefulShutdown: { signal: "SIGTERM", timeout: 15_000 },
  },
});
