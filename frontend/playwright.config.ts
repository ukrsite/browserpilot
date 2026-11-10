import { defineConfig } from "@playwright/test";

const jsonOut = process.env.PLAYWRIGHT_JSON_OUTPUT_NAME;

export default defineConfig({
  // S9: the release-tier UI specs live in tests/ui alongside the S8 console specs in tests/e2e;
  // vitest suites (tests/unit, *.test.ts) are never Playwright files and must stay out here.
  testDir: "./tests",
  testIgnore: ["**/unit/**", "**/*.test.ts"],
  timeout: 120_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  globalSetup: "./global-setup.ts",
  reporter: jsonOut ? [["json", { outputFile: jsonOut }], ["list"]] : [["list"]],
  use: {
    trace: "off",
    video: "off",
    // URLs are built from BP_UI_URL (resolved in global-setup against the compose host port)
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
