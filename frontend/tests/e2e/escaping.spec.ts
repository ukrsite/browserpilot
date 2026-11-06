import { test, expect } from "@playwright/test";
import { loginOperator, seed, UI_URL } from "./helpers/login";

test("[TC-19.9] step timeline, errors and rationale render escaped", async ({ page }) => {
  const ids = seed("escaping") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  // the failed step's error and the snapshot element name appear as literal text
  await expect(page.getByText("<img src=x onerror=\"alert(1)\">", { exact: false }).first()).toBeVisible();
  await expect(page.getByText("javascript:alert(document.cookie)", { exact: false }).first()).toBeVisible();
  expect(await page.locator("main script, main b, main i").count()).toBe(0);
  expect(await page.locator('a[href^="javascript:"]').count()).toBe(0);
  // and the model rationale string too
  await expect(page.getByText("<script>alert('xss')</script>", { exact: false }).first()).toBeVisible();
});

test("[TC-19.9] audit payload values are never markup", async ({ page }) => {
  const ids = seed("escaping") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit?task_id=${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("<script>alert('xss')</script>", { exact: false }).first()).toBeVisible();
  expect(await page.locator("main script, main b").count()).toBe(0);
});
