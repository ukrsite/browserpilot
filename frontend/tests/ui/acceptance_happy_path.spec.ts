import { test, expect, type Page } from "@playwright/test";
import { loginOperator, runSeed, UI_URL } from "../e2e/helpers/login";

// TC-A.13 (plan S9): the acceptance happy path driven entirely from the UI — login, submit, watch the
// live steps, approve the three sensitive actions in the queue, and read back the verification report
// and the audit trail. UI only: every state change below happens through a button on a page, never
// through fetch — the one run that must complete with SUCCEEDED without the test touching the API.
// The scripted NEW run (SP:NEW) gates exactly three approvals: customer create, job create, invoice
// create. The instruction carries a unique suffix so duplicate suppression cannot fold it into any
// earlier task in the stack.

const NEW_INSTRUCTION =
  "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD";

/** Reload the queue until a pending approval row is visible, then decide it from the detail card.
 *  The queue is a client-fetched list ("use client": rows appear only after the /api round trip), so
 *  the check auto-waits inside the loaded page — an immediate isVisible() after domcontentloaded
 *  races the fetch and can miss a genuinely pending row on every single cycle. */
async function approveNextPending(page: Page): Promise<void> {
  const deadline = Date.now() + 240_000;
  while (Date.now() < deadline) {
    await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
    // pending rows only — decided rows have no Approve button on their detail card
    const entry = page
      .locator("main table tbody tr")
      .filter({ hasText: /Pending/ })
      .locator('a[href^="/approvals/"]')
      .first();
    try {
      await entry.waitFor({ state: "visible", timeout: 10_000 });
    } catch {
      await page.waitForTimeout(1000); // still Loading/none — reload inside the window
      continue;
    }
    await entry.click();
    await page.waitForURL(/\/approvals\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    await page.getByRole("button", { name: /^Approve/ }).click();
    await expect(page.getByText(/Approved — the task resumed/i).first()).toBeVisible({ timeout: 30_000 });
    return;
  }
  throw new Error("no pending approval appeared in the queue within the window");
}

test("[TC-A.13] the full NEW run reaches SUCCEEDED from the UI alone", async ({ page }) => {
  test.setTimeout(600_000); // three approval round trips plus verification on the 2s poll
  runSeed(["cancel-live"]); // self-contained: an earlier leaked run would hold the profile slot (PENDING forever)
  runSeed(["script", "new"]); // SP:NEW — deterministic scripted provider for the whole run
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    await page.getByLabel("Task request").fill(`${NEW_INSTRUCTION} (acceptance A.13)`);
    await page.getByRole("button", { name: /^Start task/ }).click();
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 20_000 });
    const taskId = new URL(page.url()).pathname.split("/").pop() as string;

    // watch live steps arrive without reload (the detail page polls)
    await expect(page.locator('[data-testid="step-list"] > li').first()).toBeVisible({ timeout: 120_000 });

    // the three sensitive gates, decided in the approval queue
    for (let i = 0; i < 3; i++) await approveNextPending(page);

    await page.goto(`${UI_URL}/tasks/${taskId}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByText("Succeeded", { exact: true }).first()).toBeVisible({ timeout: 300_000 });

    // the verification report passed...
    await page.goto(`${UI_URL}/tasks/${taskId}/verification`, { waitUntil: "domcontentloaded" });
    await expect(page.getByTestId("report-verdict")).toHaveText(/Verification passed/i);

    // ...and the audit trail shows the run's own chain. Scope to the audit table's rows: the /audit
    // page is a client fetch, and before rows render getByText resolves to the page's hidden Next.js
    // flight payload, which contains every event-type string and is never visible (the TC-A.13
    // re-leg failure); the row filter auto-waits for the real table (the TC-21.1 S8 idiom).
    await page.goto(`${UI_URL}/audit?task_id=${taskId}`, { waitUntil: "domcontentloaded" });
    await expect(
      page.locator("table.audit-table tbody tr", { hasText: "task.created" }).first(),
    ).toBeVisible({ timeout: 30_000 });
    await expect(
      page.locator("table.audit-table tbody tr", { hasText: "verification.completed" }).first(),
    ).toBeVisible({ timeout: 30_000 });
  } finally {
    runSeed(["script", "tracer_customer"]); // restore the default script for everything after this file
  }
});
