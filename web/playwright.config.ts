import { defineConfig } from "@playwright/test";

export default defineConfig({
  testDir: "e2e",
  timeout: 30_000,
  workers: 1,
  forbidOnly: true,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.AFR_URL ?? "http://127.0.0.1:8000",
    viewport: { width: 1280, height: 860 },
    trace: "retain-on-failure",
  },
});
