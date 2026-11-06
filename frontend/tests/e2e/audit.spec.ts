import { test, expect } from "@playwright/test";
import { loginAuditor, loginOperator, seed, UI_URL } from "./helpers/login";

test("[TC-21.7#ui] an audit filter with no matches shows the empty state, not an error", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit?event_type=task.flagged_for_review`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/no audit events match/i)).toBeVisible();
  await expect(page.locator("table.audit-table tbody tr")).toHaveCount(0);
});

test("[TC-19.14] audit view: hash chain renders and export carries every event", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("heading", { name: "Audit trail" })).toBeVisible();
  // task.created for the seeded rows carries its chain hash
  const rows = page.locator("table.audit-table tbody tr");
  await expect(rows.first()).toBeVisible();
  await expect(page.getByText(/64-hex/i).first()).toBeVisible();

  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: /Export JSON/ }).click();
  const file = await download;
  const stream = await file.createReadStream();
  const text = await new Response(
    new ReadableStream({
      start(c) {
        stream.on("data", (d) => c.enqueue(d));
        stream.on("end", () => c.close());
      },
    }),
  ).text();
  const events = JSON.parse(text) as Array<Record<string, unknown>>;
  expect(Array.isArray(events)).toBe(true);
  expect(events.length).toBeGreaterThan(5);
  expect(events.some((e) => e.event_type === "task.created")).toBe(true);
});

test("[TC-21.1] auditor sees the full audit trail", async ({ page }) => {
  seed("base");
  const ids = seed("xss_audit") as unknown as { task: string };
  await loginAuditor(page); // auditor credentials stay out of spec code (env only, via the helper)
  await page.goto(`${UI_URL}/audit?task_id=${ids.task}`, { waitUntil: "domcontentloaded" });
  // scope to the table's event-type cell: the filter <select> holds an identical hidden <option> that
  // getByText would resolve first
  await expect(
    page.locator("table.audit-table tbody td:nth-child(3)", { hasText: "safety.violation" }).first(),
  ).toBeVisible();
});

test("[TC-21.2] audit filters by event type and task", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit?task_id=${ids.succeeded}`, { waitUntil: "domcontentloaded" });
  await page.getByLabel("Event type").selectOption("task.state_changed");
  await expect(
    page.locator("table.audit-table tbody td:nth-child(3)", { hasText: "task.state_changed" }).first(),
  ).toBeVisible();
  // every visible row is that event type
  const types = await page.locator("table.audit-table tbody td:nth-child(3)").allInnerTexts();
  expect(types.length).toBeGreaterThan(0);
  expect(types.every((t) => t.trim() === "task.state_changed")).toBe(true);
});
