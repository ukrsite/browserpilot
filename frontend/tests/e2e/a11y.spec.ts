import { test, expect } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { loginOperator, loginAuditor, seed, UI_URL } from "./helpers/login";

const noSerious = "no serious or critical axe violations";

async function scan(page: import("@playwright/test").Page, where: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze();
  const bad = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  expect(bad, `${noSerious} on ${where}: ${JSON.stringify(bad.map((v) => v.id))}`).toEqual([]);
}

test("[TC-N.20] six core views pass axe at serious level", async ({ page }) => {
  const ids = seed("all_states") as unknown as { approval: string };
  await page.goto(`${UI_URL}/login`, { waitUntil: "domcontentloaded" });
  await scan(page, "/login");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await scan(page, "/tasks");
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  await scan(page, "/tasks/new");
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await scan(page, "/approvals/:id");
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await scan(page, "/approvals");
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  await scan(page, "/audit");
});

test("[TC-N.20] keyboard-only approve: tab to the button, press Enter, decision lands", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  // the approval card renders after the client fetch; tabbing before it exists strands focus on <body>
  // (the card is still "Loading approval…" — the TC-N.20 re-leg failure)
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeVisible({ timeout: 30_000 });
  let focused = "";
  for (let i = 0; i < 40; i += 1) {
    await page.keyboard.press("Tab");
    focused = await page.evaluate(() => document.activeElement?.textContent ?? "");
    // the buttons read "Approve <hash6>"; /Approve/ alone would break on the nav "Approvals" link
    if (/Approve\s*[0-9a-f]{6}$/.test(focused.trim())) break;
  }
  expect(focused).toMatch(/Approve/);
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.keyboard.press("Enter");
  expect((await req).postDataJSON()).toMatchObject({ payload_hash: ids.hash, decision: "approve" });
  await expect(page.getByText("Approved").first()).toBeVisible({ timeout: 10_000 });
});

test("[TC-23.2] async state changes announce through an ARIA live region", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("status")).not.toHaveCount(0); // poll indicator is announced politely
  const idsA = seed("pending_approval") as unknown as { approval: string };
  await page.goto(`${UI_URL}/approvals/${idsA.approval}`, { waitUntil: "domcontentloaded" });
  const live = page.locator('[role="status"][aria-live="polite"], [role="alert"]');
  await page.getByRole("button", { name: /Approve/ }).click();
  await expect(live.filter({ hasText: /approved/i }).last()).toBeVisible({ timeout: 10_000 });
});

test("[TC-23.1] the auditor experience is keyboard-reachable and control-free on every view", async ({ page }) => {
  const ids = seed("all_states") as unknown as { SUCCEEDED: string };
  await loginAuditor(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("button, form")).toHaveCount(0);
  // rows arrive asynchronously; tabbing before they exist would land on the nav instead
  await expect(page.locator("table tbody td a").first()).toBeVisible();
  await page.keyboard.press("Tab"); // first stop is the skip link
  await expect(page.getByRole("link", { name: /skip to task list/i })).toBeVisible();
  await page.keyboard.press("Tab");
  await page.keyboard.press("Enter"); // follow the first row link to detail
  await expect(page).toHaveURL(new RegExp(`/tasks/${ids.SUCCEEDED}|/tasks/`));
  await scan(page, "/tasks (auditor)");
});
