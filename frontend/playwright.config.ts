import { defineConfig, devices } from "@playwright/test";

/**
 * End-to-end tests for critical flows. They run against the full Compose stack, which must
 * already be up (`docker compose up -d --build`), because they read emails from the worker's log.
 */
export default defineConfig({
  testDir: "e2e",
  timeout: 60_000,
  retries: 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: {
    baseURL: process.env.E2E_BASE_URL ?? "http://localhost:5173",
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
});
