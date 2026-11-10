import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, loginAuditor, seed, runSeed, UI_URL } from "./helpers/login";

async function gotoApproval(page: Page, id: string): Promise<void> {
  await page.goto(`${UI_URL}/approvals/${id}`, { waitUntil: "domcontentloaded" });
}

/** Run SQL through psql with named variables bound (`:'name'` placeholders) — ids arrive as psql
 *  -v bindings, never interpolated into the statement text (repo doctrine: zero string-built SQL).
 *  SQL goes over STDIN, not -c: psql does NOT interpolate variables in -c command strings. */
function psql(sql: string, vars: Record<string, string> = {}): string {
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) throw new Error("COMPOSE_PROJECT_NAME must be set for the psql check");
  const bindings = Object.entries(vars).flatMap(([k, v]) => ["-v", `${k}=${v}`]);
  return execFileSync(
    "docker",
    ["compose", "-p", project, "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "browserpilot",
      ...bindings, "-tA"],
    { encoding: "utf8", input: sql + "\n", maxBuffer: 16 * 1024 * 1024 },
  ).trim();
}

test("[TC-20.1] approval card renders every hashed field and the exact payload_hash", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toBeVisible();
  await expect(page.getByLabel("Amount")).toContainText("450.00");
  await expect(page.getByLabel("Currency")).toContainText("USD");
  await expect(page.getByText("csrf_token", { exact: true })).toBeVisible();
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(ids.hash);
  expect(ids.hash).toMatch(/^[0-9a-f]{64}$/); // the hash is the exact 64 lowercase hex of the payload
});

test("[TC-20.2] param-diff highlight shows expected vs observed on mismatch", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  // matching rows render without the mismatch class
  await expect(page.locator("tr.param-check").first()).toBeVisible();
  await expect(page.locator("tr.param-check.mismatch")).toHaveCount(0);
  // task params are set-once, so arm a mismatch via route interception on the detail payload
  await page.route(`${UI_URL}/api/approvals/*`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const res = await route.fetch();
    const body = await res.json();
    body.param_checks = [{ field: "amount", param: "invoice.amount", expected: "999.00", observed: "450.00", matches: false }];
    await route.fulfill({ response: res, body: JSON.stringify(body) });
  });
  await gotoApproval(page, ids.approval);
  await expect(page.locator("tr.param-check.mismatch")).toHaveCount(1);
  await expect(page.locator("tr.param-check.mismatch td").nth(2)).toHaveText("999.00");
  await expect(page.locator("tr.param-check.mismatch td").nth(3)).toHaveText("450.00");
});

test("[TC-20.3] decided history shows approved/rejected/expired/cancelled and never superseded", async ({ page }) => {
  seed("approval_history");
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  for (const s of ["Approved", "Rejected", "Expired", "Cancelled"]) {
    await expect(page.getByRole("cell", { name: s, exact: true }).first()).toBeVisible();
  }
  await expect(page.getByText(/superseded/i)).toHaveCount(0);
  // a single-status filter narrows the table
  await page.goto(`${UI_URL}/approvals?status=rejected`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("cell", { name: "Rejected", exact: true }).first()).toBeVisible();
  await expect(page.getByRole("cell", { name: "Approved", exact: true })).toHaveCount(0);
  // and an unknown value is refused by name
  await page.goto(`${UI_URL}/approvals?status=superseded`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/superseded/i).first()).toBeVisible();
});

test("[TC-20.4] two profile-scoped approvals are distinguishable", async ({ page }) => {
  const ids = seed("second_profile") as unknown as {
    first: { approval: string };
    second: { approval: string };
  };
  await loginOperator(page);
  await gotoApproval(page, ids.first.approval);
  await expect(page.getByText("Mock business app").first()).toBeVisible();
  await gotoApproval(page, ids.second.approval);
  await expect(page.getByText("Parked (UI seed)").first()).toBeVisible();
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("row")).toHaveCount(3); // header + 2 queue rows
});

test("[TC-20.5] clock-shift expiry: approve click answers 409 APPROVAL_EXPIRED", async ({ page }) => {
  test.setTimeout(240_000);
  const ids = seed("approval_expiring") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  // The claim under test is the LATE-DECISION branch of approval_decide (the click itself decides
  // the expired row, writes the system approval.expired audit row with why='late_decision' and
  // answers 409 — migration 0003). With the orchestrator up, its approvals sweeper expires the row
  // on its beat BEFORE the click lands, so the page renders the already-decided Expired card and
  // no APPROVAL_EXPIRED is ever produced by a decision request. Kill the sweeper (only the
  // orchestrator — the api serves this flow), age the row, then click: the definer function's lazy
  // expiry is the only path left that can expire it, which is exactly what TC-20.5 asserts.
  runSeed(["kill", "orchestrator"]);
  runSeed(["clock-shift", "--table", "approvals", "--id", ids.approval, "--seconds", "3700"]);
  try {
    await page.reload({ waitUntil: "domcontentloaded" });
    const approve = page.getByRole("button", { name: /Approve/ }).first();
    await expect(approve).toBeVisible({ timeout: 15_000 }); // card is client-fetched after the reload
    await approve.click();
    await expect(page.getByText("APPROVAL_EXPIRED").first()).toBeVisible();
    await expect(page.getByRole("button", { name: /Approve|Reject/ })).toHaveCount(0);
    // the row ended 'expired' through the decision path, not the sweeper
    expect(
      psql(`SELECT status::text FROM approvals WHERE id = :'aid'::uuid`, { aid: ids.approval }),
    ).toBe("expired");
  } finally {
    runSeed(["restart", "orchestrator"]); // sweeper back for the rest of the suite
  }
});

test("[TC-20.6] double-click approve: second click no-ops and button disables", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  let decisions = 0;
  await page.route(`${UI_URL}/api/approvals/*/decision`, async (route) => {
    decisions += 1;
    await new Promise((r) => setTimeout(r, 400)); // hold the first decision open to expose the race
    await route.continue();
  });
  const approve = page.getByRole("button", { name: new RegExp(`Approve.*${ids.hash.slice(0, 6)}`) });
  // force skips actionability waits so the second click lands while the first is in flight:
  // the in-flight ref guard (not just the disabled attribute) must keep it to one request
  await Promise.all([approve.click({ force: true }), approve.click({ force: true }).catch(() => undefined)]);
  await page.waitForResponse((r) => r.url().includes("/decision"), { timeout: 5000 });
  await expect(approve).toBeDisabled();
  expect(decisions).toBe(1);
  await expect(page.getByText("Approved").first()).toBeVisible();
});

test("[TC-20.7] auditor sees the approval queue with zero mutating controls", async ({ page }) => {
  seed("pending_approval");
  await loginAuditor(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toBeVisible();
  await expect(page.locator("button")).toHaveCount(0);
  await expect(page.locator("form")).toHaveCount(0);
});

test("[TC-20.8] hash echo: the decision request carries exactly the displayed hash", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: /Reject/ }).click();
  const body = (await req).postDataJSON() as { payload_hash: string; decision: string };
  expect(body.payload_hash).toBe(ids.hash);
  expect(body.decision).toBe("reject");
});

test("[TC-20.9] wrong hash via interception is refused 409 without state change", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await page.route(`${UI_URL}/api/approvals/*/decision`, async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    body.payload_hash = "f".repeat(64);
    await route.continue({ postData: JSON.stringify(body) });
  });
  await page.getByRole("button", { name: /Approve/ }).click();
  await expect(page.getByText("APPROVAL_HASH_MISMATCH").first()).toBeVisible();
  await expect(page.getByRole("button", { name: /Approve/ })).toBeEnabled();
});

test("[TC-20.10] empty queue renders the empty state", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  // unfiltered empty queue: the scope-aware copy (4862218) — never the pre-filter wording
  await expect(page.getByText(/no active or decided approvals/i)).toBeVisible();
});

test("[TC-20.11] [secret:<ref>] values render as chips, never as text", async ({ page }) => {
  const ids = seed("approval_secret_ref") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await expect(page.getByText("[secret:mock_password]")).toHaveCount(0); // no raw literal
  const chip = page.locator('[data-testid="secret-chip"]');
  await expect(chip).toHaveCount(1);
  await expect(chip).toContainText("mock_password");
  await expect(chip).toHaveAttribute("title", "value held by the worker, never displayed");
  // the non-secret fields of the same form render normally
  await expect(page.getByLabel("Username")).toContainText("svc-dispatch");
});

test("[TC-20.12] long values collapse behind an expander", async ({ page }) => {
  const ids = seed("approval_long_value") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const desc = page.getByLabel("Description");
  await expect(desc).toContainText("…");
  await desc.getByRole("button", { name: /Show full value/ }).click();
  await expect(desc).not.toContainText("…");
  await expect(desc.getByRole("button", { name: /Hide/ })).toBeVisible();
});

test("[TC-20.13] hidden antiforgery field renders by presence", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await expect(page.getByLabel("Security token")).toContainText(/present/i);
  // nothing leaks a hidden value: the payload hash is not repeated per-field
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveCount(1);
});

test("[TC-20.14] approval countdown ticks and shows expiry time", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const cd = page.locator('[data-testid="countdown"]');
  await expect(cd).toContainText(/expires in \d+m \d+s/);
  const t1 = await cd.innerText();
  await page.waitForTimeout(1600);
  expect(await cd.innerText()).not.toBe(t1);
});

test("[TC-22.9] agent_requested approvals carry no field diff", async ({ page }) => {
  const ids = seed("approval_history") as unknown as { cancelled_agent: { approval: string } };
  await loginOperator(page);
  await gotoApproval(page, ids.cancelled_agent.approval);
  await expect(page.locator("tr.param-check")).toHaveCount(0);
  await expect(page.locator("table.fields-table tr")).toHaveCount(1); // header only: no fields hashed
  await expect(page.getByText(/agent requested a pause/i)).toBeVisible();
});

test("[TC-6.25#ui] secret material never reaches the DOM", async ({ page }) => {
  const ids = seed("approval_secret_ref") as unknown as { approval: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await expect(page.locator('[data-testid="secret-chip"]')).toHaveCount(1);
  const body = await page.locator("body").innerText();
  expect(body).not.toMatch(/\[secret:/); // no raw indirection literal
  expect(body).not.toMatch(/hunter2|s3cret/i); // and no resolved value either
});

test("[TC-S.19] hash fidelity: the API payload_hash and the rendered hash are the same 64 hex", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const api = await (await page.request.get(`${UI_URL}/api/approvals/${ids.approval}`)).json();
  expect(api.payload_hash).toBe(ids.hash);
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(api.payload_hash);
});
