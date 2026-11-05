import { test, expect } from "@playwright/test";
import { loginOperator, seed, runSeed, UI_URL } from "./helpers/login";

test("[TC-14.2] cancelling a running task lands on Cancelled and removes the control", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Running").first()).toBeVisible();
  await page.getByRole("button", { name: /Cancel task/ }).click();
  await expect(page.getByText("Cancelled").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /Cancel task/ })).toHaveCount(0);
});

test("[TC-14.2] cancelling an awaiting task cancels its pending approval too", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { task: string; approval: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await page.getByRole("button", { name: /Cancel task/ }).click();
  await expect(page.getByText("Cancelled").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /Approve|Reject/ })).toHaveCount(0);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/this approval was cancelled with its task/i)).toBeVisible();
});

test("[TC-19.5] detail keeps polling: an api outage surfaces, then recovery resumes without reload", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  const status = page.locator('[data-testid="poll-status"]');
  await expect(status).toContainText(/live/i);
  runSeed(["kill", "api"]);
  await expect(status).toContainText(/reconnecting|unreachable/i, { timeout: 20_000 });
  runSeed(["restart", "api"]);
  await expect(status).toContainText(/live/i, { timeout: 60_000 });
  // still the same task view, no reload happened
  await expect(page).toHaveURL(new RegExp(`/tasks/${ids.running}`));
});
