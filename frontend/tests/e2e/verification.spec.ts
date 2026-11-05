import { test, expect, type Page } from "@playwright/test";
import { loginOperator, seed, UI_URL } from "./helpers/login";

async function gotoVerification(page: Page, taskId: string): Promise<void> {
  await page.goto(`${UI_URL}/tasks/${taskId}/verification`, { waitUntil: "domcontentloaded" });
}

test("[TC-22.1] a passed report renders the verdict and every check", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  await gotoVerification(page, ids.succeeded);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await expect(page.locator("tr.check-row")).toHaveCount(3);
  for (const rec of ["customer", "job", "invoice"]) {
    await expect(page.locator("tr.check-row").filter({ hasText: rec }).first()).toBeVisible();
  }
  await expect(page.locator("tr.check-row").filter({ hasText: "amount" }).first()).toContainText("450.00");
  await expect(page.getByTestId("safety-banner")).toHaveCount(0);
});

test("[TC-22.2] [TC-7.6#ui] a silently dropped record surfaces as a failed check", async ({ page }) => {
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  await gotoVerification(page, ids.tasks.VERIFICATION_FAILED);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification failed");
  await expect(page.getByTestId("safety-banner")).toContainText(/non-draft/i);
  const failed = page.locator("tr.check-row").filter({ hasText: "exists" });
  await expect(failed).toContainText("record not found");
});

test("[TC-22.3] a force-finalized invoice fails the draft check with its attempts", async ({ page }) => {
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  await gotoVerification(page, ids.tasks.VERIFICATION_FAILED);
  const row = page.locator("tr.check-row").filter({ hasText: "status_draft" });
  await expect(row).toContainText("draft");
  await expect(row).toContainText("finalized");
  await expect(row.locator('[data-testid="attempt-row"]')).toHaveCount(2);
  await expect(page.getByText(/force-finalized/i).first()).toBeVisible();
});

test("[TC-7.6] records created before the failure are listed as partially done", async ({ page }) => {
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.tasks.VERIFICATION_FAILED}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/partially completed/i)).toBeVisible();
  const created = page.locator('[data-testid="created-records"] li');
  await expect(created).toHaveCount(3);
});

test("[TC-22.4#ui] the verification view answers every task state", async ({ page }) => {
  const ids = seed("all_states") as unknown as { [k: string]: string };
  await loginOperator(page);
  await gotoVerification(page, ids.SUCCEEDED);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await gotoVerification(page, ids.VERIFYING);
  await expect(page.getByTestId("report-verdict")).toHaveText(/pending/i);
  await expect(page.locator("tr.check-row")).toHaveCount(0);
  await gotoVerification(page, ids.RUNNING);
  await expect(page.getByText(/no verification report yet/i)).toBeVisible();
});

test("[TC-22.6] failed attempts are rendered with their outcomes", async ({ page }) => {
  const ids = seed("all_states") as unknown as { FAILED_VERIFY: string };
  await loginOperator(page);
  await gotoVerification(page, ids.FAILED_VERIFY);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification failed");
  // scope to the failing invoice row: the passing checks above it carry server-synthesized
  // single-attempt rows ("ok", no detail), so a first() pick would land there instead
  const row = page.locator("tr.check-row").filter({ hasText: "invoice" });
  await expect(row.locator('[data-testid="attempt-row"]')).toContainText(/not found/i);
});

test("[TC-22.7] expected vs actual show visible-whitespace markers", async ({ page }) => {
  const ids = seed("report_whitespace") as unknown as { task: string };
  await loginOperator(page);
  await gotoVerification(page, ids.task);
  const row = page.locator("tr.check-row").filter({ hasText: "customer" });
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("Beta⇥Heating");
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("·Ltd·");
  await expect(row.locator('[data-testid="check-actual"]')).toContainText("⍽");
  expect(await page.locator(".ws-marker").count()).toBeGreaterThanOrEqual(6);
});

test("[TC-22.8] a VERIFYING task shows the pending panel, not an error", async ({ page }) => {
  const ids = seed("all_states") as unknown as { VERIFYING: string; RUNNING: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.VERIFYING}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/verification pending/i)).toBeVisible(); // 409 VERIFICATION_PENDING state
  await expect(page.getByRole("link", { name: /verification report/i })).toBeVisible();
  void ids.RUNNING;
});

test("[TC-12.18] an overdue verification warns on its report page", async ({ page }) => {
  const ids = seed("verification_overdue") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  // exact chip text: the seeded instruction ("Verification overdue display row.") would collide otherwise
  await expect(page.getByText("Verification overdue", { exact: true })).toBeVisible();
});
