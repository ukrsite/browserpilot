import { test, expect } from "@playwright/test";
import { loginOperator, runSeed, seed, UI_URL } from "./helpers/login";

test("[TC-15.6] double-clicking submit sends exactly one request with one Idempotency-Key", async ({ page }) => {
  seed("base");
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    const posts: Array<{ key: string | undefined }> = [];
    await page.route(`${UI_URL}/api/tasks`, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      posts.push({ key: route.request().headers()["idempotency-key"] });
      await route.continue();
    });
    await page.getByLabel("Task request").fill("Create a customer for Echo Venturing.");
    const submit = page.getByRole("button", { name: /^Start task/ });
    await Promise.all([submit.click({ force: true }), submit.click({ force: true }).catch(() => undefined)]);
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    expect(posts.length).toBe(1);
    expect(posts[0].key).toMatch(/^[\w-]{16,64}$/); // one stable key for the rendered form
    await expect(page.getByText(/Pending|Running/).first()).toBeVisible();
  } finally {
    // the continue()d POST creates a REAL run; left uncancelled it parks at the tracer script's
    // sensitive gate and holds the profile's one-active slot, starving every later live spec
    runSeed(["cancel-live"]);
  }
});

test("[TC-15.6] an empty request is refused client-side before any network call", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  let posts = 0;
  await page.route(`${UI_URL}/api/tasks`, async (route) => {
    if (route.request().method() === "POST") posts += 1;
    await route.continue();
  });
  await page.getByRole("button", { name: /^Start task/ }).click();
  await expect(page.getByText(/describe what to do/i)).toBeVisible();
  await page.waitForTimeout(500);
  expect(posts).toBe(0);
});
