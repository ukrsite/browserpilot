import { test, expect, type Page } from "@playwright/test";
import { loginOperator, runSeed, seed, UI_URL } from "./helpers/login";

// ui_seed cancel-live is the cheap pre-test hygiene: it idempotently ensures the operator/auditor
// users exist (a bare `make up-test` seeds no users — browser login 401s otherwise) and frees any
// profile slot left non-terminal by an earlier spec.
test.beforeEach(() => {
  runSeed(["cancel-live"]);
});

// Gate 8 / code-review MAJOR regression: a failed data fetch must render a NAMED failure state —
// never an empty queue, an empty trail, a clear approval queue, a stuck Loading, or a "no report"
// verdict (fix batch 7494a10 + c0cbfdd). Each test logs in first (so session/CSRF traffic is
// untouched), then aborts only the page's data GETs and asserts the banner AND the absence of the
// empty-state line it must never be confused with.
async function abortDataGets(page: Page, urlGlob: string): Promise<void> {
  await page.route(urlGlob, (route) =>
    route.request().method() === "GET" ? route.abort() : route.fallback(),
  );
}

test("approval queue outage renders a failure banner, not a clear queue", async ({ page }) => {
  await loginOperator(page);
  await abortDataGets(page, "**/api/approvals*");
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "not a clear queue" })).toBeVisible();
  await expect(page.getByText("No active or decided approvals.")).toHaveCount(0);
  await expect(page.getByText("Loading…")).toHaveCount(0);
});

test("audit trail outage renders a failure banner, not an empty trail", async ({ page }) => {
  await loginOperator(page);
  await abortDataGets(page, "**/api/audit*");
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "not an empty trail" })).toBeVisible();
  await expect(page.getByText("No audit events match.")).toHaveCount(0);
  await expect(page.getByText("Loading…")).toHaveCount(0);
});

test("task list outage renders a failure banner, not an empty queue", async ({ page }) => {
  await loginOperator(page);
  await abortDataGets(page, "**/api/tasks");
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "not an empty queue" })).toBeVisible();
  await expect(page.getByText("No tasks yet.")).toHaveCount(0);
});

test("profile list outage on new-task names the failure but keeps the default-profile path", async ({
  page,
}) => {
  await loginOperator(page);
  await abortDataGets(page, "**/api/profiles*");
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "default profile" })).toBeVisible();
  // the form stays usable: submission without target_profile is a legitimate default path
  await expect(page.getByLabel("Task request")).toBeVisible();
  await expect(page.getByRole("button", { name: /Start task/ })).toBeEnabled();
});

test("verification report fetch failure names the outage, never shows 'no report yet'", async ({
  page,
}) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await abortDataGets(page, `**/api/tasks/${ids.running}*`);
  await page.goto(`${UI_URL}/tasks/${ids.running}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "verdict is unknown" })).toBeVisible();
  await expect(page.getByText("No verification report yet.")).toHaveCount(0);
  await expect(page.getByText("Loading verification report…")).toHaveCount(0);
});
