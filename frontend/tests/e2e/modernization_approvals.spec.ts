import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, loginAuditor, seed, UI_URL, REPO } from "./helpers/login";

// Slice 4 — ui-modernization approvals queue + detail card (skeleton, sticky rails, tri-state
// utilities, retry). Cases: docs/qa/ui-modernization_test_cases.md §3.4 (TC-4.1–TC-4.12); plan
// §0.5 tag discipline (discrete [TC-x.y] titles; the six suite-reference cases TC-4.2/4.5/4.8/
// 4.9/4.10/4.11 re-assert the approval-queue/detail outcomes the referenced pre-existing spec
// covers, against the modernized surfaces, plus a zero-diff assertion on that file).
// Class-level DOM assertions only — the "Approve <hash6>" / "Reject <hash6>" text contract, the
// busy-ref double-fire guard and every literal copy string are held byte-for-byte; only classes
// and structure change.

const QUEUE_SPEC = "frontend/tests/e2e/approval_queue.spec.ts";

/** Delay the first GET matching urlGlob (route intercept, the modernization_tracer pattern);
 *  later requests fall through untouched — exactly the "first fetch pending" window the
 *  skeleton cases observe. */
async function delayFirstGet(page: Page, urlGlob: string, ms: number): Promise<void> {
  let first = true;
  await page.route(urlGlob, async (route) => {
    if (route.request().method() !== "GET") {
      await route.fallback();
      return;
    }
    if (first) {
      first = false;
      await new Promise((resolve) => setTimeout(resolve, ms));
    }
    await route.fallback();
  });
}

/** Abort every GET matching urlGlob (the load_failures pattern) — a failed first fetch. */
async function abortDataGets(page: Page, urlGlob: string): Promise<void> {
  await page.route(urlGlob, (route) =>
    route.request().method() === "GET" ? route.abort() : route.fallback(),
  );
}

/** Zero-diff check vs base 58e14d6 on a referenced pre-existing spec (§0.5-2/5): the referenced
 *  mvp file must stay byte-identical (NFR-24 / AC-32). */
function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", "58e14d6", "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to base 58e14d6 (NFR-24 / AC-32)`).toBe(0);
}

test("[TC-4.1] a delayed first queue fetch shows the aria-busy skeleton, never row text or inline styles", async ({ page }) => {
  seed("pending_approval");
  await loginOperator(page);
  // /tasks polling never touches the approvals API, so the next approvals GET is the one we hold
  await delayFirstGet(page, "**/api/approvals*", 3000);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });

  // Pending window: the queue area renders the text-free loading skeleton (FR-73) — never any
  // final row content, never a plain "Loading…" line, never an inline style (CSP).
  const skeleton = page.locator(".skeleton");
  await expect(skeleton).toBeVisible();
  await expect(skeleton).toHaveAttribute("aria-busy", "true");
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toHaveCount(0);
  await expect(page.getByRole("cell", { name: "Pending", exact: true })).toHaveCount(0);
  await expect(page.locator("main [style]")).toHaveCount(0);

  // Response arrives: content swaps in instantly with no skeleton residue.
  await expect(page.getByRole("link", { name: "Create an invoice for Beta Heating Ltd." })).toBeVisible();
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("[TC-4.2] the modernized queue keeps sticky headers, 3px rails and every hashed detail fact; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): re-asserts the card facts the queue's detail page covers
  // (TC-20.1 mvp outcome) against the modernized surfaces, plus the FR-72 queue scroll contract.
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });

  // FR-72: the queue table scrolls inside .table-scroll and its header row sticks; the status-rail
  // signature is unchanged by the restyle.
  await expect(page.locator(".table-scroll")).toHaveCount(1);
  await expect(page.locator(".table-scroll table.grid th").first()).toHaveCSS("position", "sticky");
  const rail = page.locator("table.grid tbody tr.rail > td:first-child").first();
  await expect(rail).toHaveCSS("border-left-width", "3px");

  // The detail card behind the row link still carries every hashed fact verbatim: exact payload
  // hash on the mono strip, the labeled fields, and the hash-echoed decision buttons (TC-20.1 mvp).
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toBeVisible();
  await expect(page.getByLabel("Amount")).toContainText("450.00");
  await expect(page.getByLabel("Currency")).toContainText("USD");
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(ids.hash);
  expect(ids.hash).toMatch(/^[0-9a-f]{64}$/);
  const approve = page.getByRole("button", { name: new RegExp(`Approve.*${ids.hash.slice(0, 6)}`) });
  await expect(approve).toBeVisible();

  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.3] the modernized card keeps the fingerprint strip, secret chips and param-diff semantics identical to base", async ({ page }) => {
  const ids = seed("approval_secret_ref") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });

  // Mono fingerprint strip with the exact hash; the [secret:<ref>] indirection stays a chip, the
  // literal never reaches the DOM (TC-20.11 mvp outcome).
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(ids.hash);
  const chip = page.locator('[data-testid="secret-chip"]');
  await expect(chip).toHaveCount(1);
  await expect(chip).toHaveAttribute("title", "value held by the worker, never displayed");
  expect(await page.locator("body").innerText()).not.toMatch(/\[secret:/);
  await expect(page.getByLabel("Username")).toContainText("svc-dispatch");

  // Param-diff semantics unchanged (TC-20.2 mvp outcome): arming a mismatch via interception on the
  // detail payload highlights exactly the expected/observed cells.
  await page.route(`${UI_URL}/api/approvals/*`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const res = await route.fetch();
    const body = await res.json();
    body.param_checks = [{ field: "amount", param: "invoice.amount", expected: "999.00", observed: "450.00", matches: false }];
    await route.fulfill({ response: res, body: JSON.stringify(body) });
  });
  await page.reload({ waitUntil: "domcontentloaded" });
  await expect(page.locator("tr.param-check.mismatch")).toHaveCount(1);
  await expect(page.locator("tr.param-check.mismatch td").nth(2)).toHaveText("999.00");
  await expect(page.locator("tr.param-check.mismatch td").nth(3)).toHaveText("450.00");
});

test("[TC-4.4] approving from the modernized card goes through the unchanged endpoint contract and moves the item to history", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  let decisionRequests = 0;
  page.on("request", (r) => {
    if (r.url().includes("/decision")) decisionRequests += 1;
  });
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: new RegExp(`Approve.*${ids.hash.slice(0, 6)}`) }).click();
  expect((await req).postDataJSON()).toMatchObject({ decision: "approve", payload_hash: ids.hash });
  await expect(page.getByText("Approved — the task resumed.")).toBeVisible(); // Announcer reused, not reimplemented
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("cell", { name: "Approved", exact: true }).first()).toBeVisible();
  expect(decisionRequests).toBe(1); // zero new fetch paths
});

test("[TC-4.5] the reject path on the modernized card answers through the same contract and lands in history; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): the reject outcome the mvp legs cover (rejected approval
  // with reason, task terminal) re-asserted against the restyled card + zero-diff.
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: new RegExp(`Reject.*${ids.hash.slice(0, 6)}`) }).click();
  expect((await req).postDataJSON()).toMatchObject({ decision: "reject", payload_hash: ids.hash });
  await expect(page.getByText("Rejected — the task was cancelled.")).toBeVisible();
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("cell", { name: "Rejected", exact: true }).first()).toBeVisible();
  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.6] the auditor sees queue and card with zero controls on the modernized surfaces", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginAuditor(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toBeVisible();
  await expect(page.locator("button")).toHaveCount(0);
  await expect(page.locator("form")).toHaveCount(0);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible(); // read-only detail intact
  await expect(page.locator("button")).toHaveCount(0);
  await expect(page.locator("form")).toHaveCount(0);
});

test("[TC-4.7] a failed first queue or card fetch shows the error state — never the empty state, never missing fields — and retry recovers", async ({ page }) => {
  // Queue leg (FR-75 / AC-35): failure ≠ empty, then the failed branch's only control (retry)
  // recovers to the genuinely-empty presentation.
  seed("base");
  await loginOperator(page);
  await abortDataGets(page, "**/api/approvals*");
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "not a clear queue" })).toBeVisible();
  await expect(page.locator(".error-state")).toBeVisible();
  await expect(page.getByText("No active or decided approvals.")).toHaveCount(0);
  await expect(page.getByText("Loading…")).toHaveCount(0);
  await expect(page.locator(".skeleton")).toHaveCount(0);
  await page.unroute("**/api/approvals*");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.getByText("No active or decided approvals.")).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.getByRole("button", { name: "Retry" })).toHaveCount(0); // failed-branch-only control

  // Card leg: an unreachable detail fetch renders the error state, mutually exclusive with any
  // partial card (either all hashed fields present or the error state).
  const ids = seed("pending_approval") as unknown as { approval: string };
  await page.goto("about:blank");
  await abortDataGets(page, "**/api/approvals/**");
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "The console could not load this approval." })).toBeVisible();
  await expect(page.locator(".error-state")).toBeVisible();
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveCount(0);
  await expect(page.locator("table.fields-table")).toHaveCount(0);
  await page.unroute("**/api/approvals/**");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible();
  await expect(page.locator(".error-banner")).toHaveCount(0);
});

test("[TC-4.8] expired, cancelled and stale-hash cards keep their mvp presentations with refined error styling; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): the expired/cancelled/409 outcomes re-asserted against the
  // modernized card + zero-diff.
  const hist = seed("approval_history") as unknown as {
    expired: { approval: string };
    cancelled: { approval: string };
  };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${hist.expired.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("approval expired before a decision was recorded.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Approve|Reject/ })).toHaveCount(0);
  await page.goto(`${UI_URL}/approvals/${hist.cancelled.approval}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("This approval was cancelled with its task.")).toBeVisible();
  await expect(page.getByRole("button", { name: /Approve|Reject/ })).toHaveCount(0);

  // Stale-hash 409 (TC-20.9 mvp outcome): the refusal names the code in the refined error banner
  // and the buttons stay enabled — mapping logic and copy semantics unchanged.
  seed("pending_approval");
  await page.route(`${UI_URL}/api/approvals/*/decision`, async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    body.payload_hash = "f".repeat(64);
    await route.continue({ postData: JSON.stringify(body) });
  });
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  await page.locator("table.grid tbody tr td a").first().click();
  await page.getByRole("button", { name: /^Approve/ }).click();
  await expect(page.getByText("APPROVAL_HASH_MISMATCH").first()).toBeVisible();
  await expect(page.locator('[role="alert"].error-state')).toBeVisible();
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeEnabled();

  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.9] the empty queue states its actual scope in both variants, unfiltered copy distinct from filtered; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): the scope-aware empty-state invariant (commit 4862218)
  // re-asserted on the modernized surface + zero-diff.
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
  const empty = page.getByText("No active or decided approvals.", { exact: true });
  await expect(empty).toBeVisible();
  await expect(page.locator(".empty-state")).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  await page.goto(`${UI_URL}/approvals?status=rejected`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText('No approvals with status "rejected".')).toBeVisible();
  await expect(empty).toHaveCount(0); // filtered copy ≠ unfiltered copy
  await expect(page.locator(".error-state")).toHaveCount(0);
  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.10] a 2000-char value collapses behind the expander on the modernized card, full value reachable; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): the truncation/expander contract re-asserted + zero-diff.
  const ids = seed("approval_long_value") as unknown as { approval: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  const desc = page.getByLabel("Description");
  await expect(desc).toContainText("…");
  await desc.getByRole("button", { name: /Show full value/ }).click();
  await expect(desc).not.toContainText("…");
  await expect(desc.getByRole("button", { name: /Hide/ })).toBeVisible();
  expect(await desc.innerText()).toContain("Line 1 annual service parts and labour.");
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveCount(1); // hash still reachable
  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.11] a param mismatch on the modernized card stays a decision prompt, not an auto-reject; referenced spec stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): the mismatch-never-auto-rejects outcome (the diff highlight
  // remains the card's single chromatic accent) re-asserted + zero-diff.
  const ids = seed("pending_approval") as unknown as { approval: string; hash: string };
  await loginOperator(page);
  await page.route(`${UI_URL}/api/approvals/*`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const res = await route.fetch();
    const body = await res.json();
    body.param_checks = [{ field: "amount", param: "invoice.amount", expected: "4500.00", observed: "450.00", matches: false }];
    await route.fulfill({ response: res, body: JSON.stringify(body) });
  });
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });
  const mismatchCell = page.locator("tr.param-check.mismatch td").nth(2);
  await expect(mismatchCell).toHaveText("4500.00");
  // the mismatch cell is painted from a state token (the card's only chromatic element): its
  // computed color is genuinely chromatic (channels differ), unlike the console's monochrome text
  const cellColor = await mismatchCell.evaluate((el) => getComputedStyle(el).color);
  const [r, g, b] = cellColor.match(/\d+/g)!.map(Number);
  expect(!(r === g && g === b), `expected a chromatic state color, got ${cellColor}`).toBe(true);
  // the operator can still approve — a mismatch never disables the decision
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: new RegExp(`Approve.*${ids.hash.slice(0, 6)}`) }).click();
  expect((await req).postDataJSON()).toMatchObject({ decision: "approve", payload_hash: ids.hash });
  expectZeroDiff(QUEUE_SPEC);
});

test("[TC-4.12] a delayed first detail fetch renders the asserted loading string inside the aria-busy skeleton", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as { approval: string };
  await loginOperator(page);
  await delayFirstGet(page, "**/api/approvals/**", 3000);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "domcontentloaded" });

  // The condition-5 literal survives, now inside the skeleton presentation (FR-73/FR-78): the
  // shimmer carries aria-busy and the exact string, and nothing renders as an inline style.
  const skeleton = page.locator(".skeleton");
  await expect(skeleton).toBeVisible();
  await expect(skeleton).toHaveAttribute("aria-busy", "true");
  await expect(skeleton.getByText("Loading approval…")).toBeVisible();
  await expect(page.locator("main [style]")).toHaveCount(0);

  // Arrives instantly into the full card with no skeleton residue.
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible();
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});
