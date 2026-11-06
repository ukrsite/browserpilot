import { test, expect } from "@playwright/test";
import { loginOperator, loginAuditor, seed, runSeed, UI_URL, OLIVIA_PASSWORD, expectReadOnly } from "./helpers/login";

test("[TC-1.1] login form: wrong credentials refused, correct lands on tasks, logout returns", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page).toHaveURL(/\/login/); // anonymous deep-link redirects to the login page
  await page.getByLabel("Username").fill("olivia");
  await page.getByLabel("Password").fill("definitely-wrong");
  await page.getByRole("button", { name: /^Log in/ }).click();
  await expect(page.getByText(/invalid username or password/i)).toBeVisible();
  await page.getByLabel("Password").fill(OLIVIA_PASSWORD);
  await page.getByRole("button", { name: /^Log in/ }).click();
  await page.waitForURL(/\/tasks$/);
  await page.getByRole("link", { name: /Log out/ }).click();
  await page.waitForURL(/\/login/);
});

test("[TC-1.6#ui] idle timeout: shifting the session ages it out, next visit bounces to login", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  runSeed(["clock-shift", "--table", "sessions", "--id", "olivia", "--seconds", "7200"]);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await page.waitForURL(/\/login/);
  await expect(page.getByText(/session expired/i)).toBeVisible();
});

test("[TC-19.7] an unauthenticated deep link to any task page redirects to login", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  await expect(page).toHaveURL(/\/login/); // the session guard wraps every page, detail included
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  await expect(page).toHaveURL(/\/login/);
});

test("[TC-26.8] an auditor sees the overdue marker on a task page — read-only", async ({ page }) => {
  const ids = seed("interrupted_overdue") as unknown as { overdue: string };
  await loginAuditor(page);
  await page.goto(`${UI_URL}/tasks/${ids.overdue}`, { waitUntil: "domcontentloaded" });
  // exact chip text: the seeded instruction ("Verification overdue display row.") would collide otherwise
  await expect(page.getByText("Verification overdue", { exact: true })).toBeVisible();
  await expectReadOnly(page);
});

test("[TC-1.3] auditor browses every task state read-only", async ({ page }) => {
  const ids = seed("all_states") as unknown as { [k: string]: string };
  await loginAuditor(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  for (const badge of ["Pending", "Running", "Awaiting approval", "Verifying", "Succeeded", "Failed", "Cancelled"]) {
    await expect(page.getByRole("cell", { name: badge, exact: true }).first()).toBeVisible();
  }
  await expectReadOnly(page);
  // task detail renders for the auditor too — read-only
  await page.goto(`${UI_URL}/tasks/${ids.SUCCEEDED}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Succeeded display row.")).toBeVisible();
  await expectReadOnly(page);
});
