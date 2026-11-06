import { test, expect } from "@playwright/test";
import { loginOperator, seed, UI_URL } from "./helpers/login";

test("[TC-S.28] hostile audit payloads render as text; zero scripts, dialogs, live links", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  const ids = seed("xss_audit") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit?task_id=${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("<script>alert('xss')</script>").first()).toBeVisible(); // literal, escaped
  expect(await page.locator("main script").count()).toBe(0);
  expect(await page.locator('a[href^="javascript:"]').count()).toBe(0);
  expect(await page.locator('img[src="x"]').count()).toBe(0);
  expect(dialogs).toEqual([]);
});

test("[TC-S.28] hostile approval payloads never execute either", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  const ids = seed("escaping") as unknown as { task: string; approval: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("<script>alert('xss')</script>", { exact: false }).first()).toBeVisible();
  expect(await page.locator("main script, main b").count()).toBe(0);
  expect(await page.locator('a[href^="javascript:"]').count()).toBe(0);
  expect(dialogs).toEqual([]);
});

test("[TC-2.19] hostile task summaries render inert on list and detail", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  const ids = seed("escaping") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("<img", { exact: false }).first()).toBeVisible();
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("javascript:alert(document.cookie)", { exact: false }).first()).toBeVisible();
  expect(await page.locator("main script, main img, main b").count()).toBe(0);
  expect(dialogs).toEqual([]);
});
