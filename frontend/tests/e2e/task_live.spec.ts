import { test, expect } from "@playwright/test";
import { loginOperator, seed, runSeed, UI_URL } from "./helpers/login";

test("[TC-2.2] a live new task streams steps into the detail view through the 2s poll", async ({ page }) => {
  seed("base");
  runSeed(["script", "tracer_customer", "--sleep", "12"]); // intake stalls 12s, then the flow runs for real
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    await page.getByLabel("Task request").fill("Create a customer for Echo Venturing.");
    await page.getByRole("button", { name: /^Start task/ }).click();
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    await expect(page.getByText(/Pending|Running/).first()).toBeVisible({ timeout: 10_000 });
    // steps appear over time without reload: watch the count climb
    let previous = await page.locator('[data-testid="step-list"] > li').count();
    for (let attempt = 0; attempt < 25; attempt += 1) {
      await page.waitForTimeout(4000);
      const now = await page.locator('[data-testid="step-list"] > li').count();
      if (now >= 3 && now > previous) break;
      previous = now;
    }
    expect(previous).toBeLessThanOrEqual(40);
    expect(await page.locator('[data-testid="step-list"] > li').count()).toBeGreaterThanOrEqual(3);
    await expect(page.locator('[data-testid="poll-status"]')).toContainText(/live/i);
  } finally {
    runSeed(["script", "tracer_customer"]); // restore the default (no-sleep) orchestrator
    // this spec's run reaches the tracer script's sensitive gate and parks; it must not leak onward
    runSeed(["cancel-live"]);
  }
});
