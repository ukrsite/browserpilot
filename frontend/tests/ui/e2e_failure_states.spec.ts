import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, runSeed, seed, UI_URL } from "../e2e/helpers/login";

// TC-A.21#ui + the real counterparts of the S8-seeded failure displays (plan S9, lines around §571):
// every leg below fails a LIVE run through its genuine mechanism — a provider outage across every
// gateway retry, a stalled run past its lease (the same janitor terminalization the base leg proves),
// a verifier kill past the overdue threshold, and
// an injected post-execution audit failure — and asserts the UI renders the FR-48 code, flags and
// records honestly. The S8 suite proved the same surfaces render from seeded rows; this file proves
// the rows that reach them are produced end-to-end.

const NEW_INSTRUCTION =
  "Create a new customer Beta Heating, a job boiler repair for that customer, and a draft invoice for 450.00 USD";
const TRACER_INSTRUCTION = "Create a customer for Echo Venturing.";

/** Run SQL through psql with named variables bound (`:'name'` placeholders) — ids arrive as psql
 *  -v bindings, never interpolated into the statement text (repo doctrine: zero string-built SQL,
 *  tests included; psql substitutes :'name' with a properly quoted literal client-side). The SQL
 *  goes over STDIN, not -c: psql does NOT interpolate variables in -c command strings, only in
 *  files/stdin. */
function psql(sql: string, vars: Record<string, string> = {}): string {
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) throw new Error("COMPOSE_PROJECT_NAME must be set for the psql fault injection");
  const bindings = Object.entries(vars).flatMap(([k, v]) => ["-v", `${k}=${v}`]);
  return execFileSync(
    "docker",
    ["compose", "-p", project, "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "browserpilot",
      ...bindings, "-tA"],
    { encoding: "utf8", input: sql + "\n", maxBuffer: 16 * 1024 * 1024 },
  ).trim();
}

async function submitFromUi(page: Page, instruction: string): Promise<string> {
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  await page.getByLabel("Task request").fill(instruction);
  await page.getByRole("button", { name: /^Start task/ }).click();
  await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 20_000 });
  return new URL(page.url()).pathname.split("/").pop() as string;
}

async function openTask(page: Page, taskId: string): Promise<void> {
  await page.goto(`${UI_URL}/tasks/${taskId}`, { waitUntil: "domcontentloaded" });
}

/** Reload the queue until a pending approval row appears, then approve it from the detail card.
 *  The queue list is client-fetched ("use client" page, rows render after the /api round trip), so
 *  the check must auto-wait within the loaded page — an immediate isVisible() right after
 *  domcontentloaded races the fetch and loses on every cycle (row present in the end-of-test
 *  snapshot yet never "seen" by the poll loop: the TC-A.13 re-leg failure). */
async function approveNextPending(page: Page): Promise<void> {
  const deadline = Date.now() + 240_000;
  while (Date.now() < deadline) {
    await page.goto(`${UI_URL}/approvals`, { waitUntil: "domcontentloaded" });
    // pending rows only — the default "All active and decided" listing also shows decided rows,
    // whose detail cards have no Approve button
    const entry = page
      .locator("main table tbody tr")
      .filter({ hasText: /Pending/ })
      .locator('a[href^="/approvals/"]')
      .first();
    try {
      await entry.waitFor({ state: "visible", timeout: 10_000 });
    } catch {
      await page.waitForTimeout(1000); // still Loading/none: reload and retry inside the window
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

async function waitBadge(page: Page, taskId: string, want: RegExp, timeoutMs: number): Promise<void> {
  const deadline = Date.now() + timeoutMs;
  for (;;) {
    await openTask(page, taskId);
    // auto-wait for the badge within the loaded page — the detail view is client-polled, so an
    // immediate isVisible() right after navigation can miss a state that is already true
    const badge = page.getByText(want).first();
    const seen = await badge
      .waitFor({ state: "visible", timeout: 8_000 })
      .then(() => true)
      .catch(() => false);
    if (seen) return;
    if (Date.now() > deadline) throw new Error(`task ${taskId} never showed a badge matching ${want}`);
    await page.waitForTimeout(1500);
  }
}

test("[TC-11.7] a provider contract violation fails the run and the UI shows its FR-48 code", async ({ page }) => {
  test.setTimeout(240_000);
  runSeed(["cancel-live"]); // self-contained: never queue behind a leaked run on the profile slot
  // SP:provider_error — the provider raises ProviderTransientError on all three gateway attempts of
  // the extraction call, so intake fails fast with MODEL_PROVIDER_ERROR (the exact lever
  // test_provider_faults.py pins for this code; the old SP:fault emitted raw garbage instead, which
  // routes through _malformed retries to INSUFFICIENT_TASK_DETAILS — a different FR-48 code).
  runSeed(["script", "provider_error"]);
  try {
    await loginOperator(page);
    const taskId = await submitFromUi(page, `${TRACER_INSTRUCTION} (failure-states provider outage)`);
    await waitBadge(page, taskId, /Failed/, 120_000);
    await expect(page.getByTestId("fr48-code")).toHaveText("MODEL_PROVIDER_ERROR"); // intake.py: provider errors fail the PENDING task with this code
  } finally {
    runSeed(["script", "tracer_customer"]);
  }
});

test("[TC-12.18] an interrupted run shows WORKER_INTERRUPTED and the review flag in the real stack", async ({ page }) => {
  test.setTimeout(300_000);
  runSeed(["cancel-live"]); // self-contained: never queue behind a leaked run on the profile slot
  // SP:interrupt — a 63-step loop whose sensitive gate sits at step 25, inside max_steps = 40, so the
  // run parks AWAITING_APPROVAL long before any step limit (the old 63-step loop script died of
  // STEP_LIMIT_EXCEEDED before the restart could land, and the old 25 s stall held the loop mid-call).
  // The customer name is unique to this fixture, so the create validates (zero-match duplicate guard)
  // regardless of what earlier specs left in the mock app. The orchestrator is then killed — the
  // verifier stays up — so its lease is never renewed again; the clock shift ages it 61 s past
  // lease_left; and the recreated instance's startup_recovery terminalizes the parked run immediately
  // (recovery.py: AWAITING_APPROVAL is a cutoff status — the pending approval is cancelled, the gate
  // step goes to failed, WORKER_INTERRUPTED + review flag, exactly what the live janitor would do).
  // Kill-then-shift-then-recreate is deterministic; the forbidden shape is kill+start on a live lease,
  // which re-dispatched the parked run before expiry (the S7c race).
  runSeed(["script", "interrupt"]);
  try {
    await loginOperator(page);
    const taskId = await submitFromUi(page, `${TRACER_INSTRUCTION} (failure-states interrupt)`);
    await waitBadge(page, taskId, /Awaiting approval/, 240_000); // parked AT the gate — never PENDING
    runSeed(["kill", "orchestrator"]); // the owning instance is gone: renewal stops; verifier untouched
    runSeed(["clock-shift", "--table", "tasks", "--id", taskId, "--column", "lease_expires_at", "--seconds", "61"]);
    runSeed(["script", "tracer_customer"]); // recreate AFTER the shift: startup_recovery fails the lapsed run
    await waitBadge(page, taskId, /Failed/, 120_000); // the recovery verdict, not a resumed run
    await expect(page.getByTestId("fr48-code")).toHaveText("WORKER_INTERRUPTED");
    await expect(page.getByText("Needs operator review").first()).toBeVisible(); // the flagged pairing of TC-12.18's UI half
    // step_state has no 'pending' label — the non-terminal set is proposed/awaiting_approval/
    // approved/dispatched; the janitor moves dispatched sensitive steps to outcome_unknown (recovery.py).
    const live = psql(
      `SELECT count(*) FROM task_steps WHERE task_id = :'tid'::uuid` +
        ` AND state IN ('proposed', 'awaiting_approval', 'approved', 'dispatched')`,
      { tid: taskId },
    );
    expect(Number(live), "steps left live after terminalization").toBe(0);
  } finally {
    runSeed(["script", "tracer_customer"]);
  }
});

test("[TC-7.16] a stuck VERIFYING run gets the overdue marker, completes once the verifier is back", async ({ page }) => {
  test.setTimeout(420_000);
  // Self-containment (S9 re-leg): cancel-live drains the queue, a state seed rewrites the BACKEND,
  // but the target app has its OWN database that neither clears — an Echo Venturing created by an
  // earlier live spec (task_live) made this run's create fail the zero-match duplicate guard at
  // validation (step #6 invalid -> PLAN_EXHAUSTED long before VERIFYING; the suite-leg failure with
  // the same spec green on a fresh stack). mock-reset wipes the target app to its migration
  // baseline. The script reload force-recreates the orchestrator — a fresh provider cursor no
  // concurrent session can consume (the S7c ScriptSwitch lesson), with no retry loops anywhere.
  runSeed(["cancel-live"]); // never queue behind a leaked run on the profile slot
  seed("base"); // empty backend queue (task_live's run goes terminal in the reset)
  runSeed(["mock-reset"]); // fresh target app: the create validates with zero matches
  runSeed(["script", "tracer_customer"]); // clean process + fresh cursor
  runSeed(["kill", "verifier"]); // kill BEFORE submit: no verification can race the shift below
  try {
    await loginOperator(page);
    const taskId = await submitFromUi(page, `${TRACER_INSTRUCTION} (failure-states overdue)`);
    for (let i = 0; i < 60; i++) {
      // Record-scoped decision: approve exactly the approval THIS task raised, never "any Pending
      // row in the queue" — a foreign stale row would be consumed here and this gate left unapproved.
      const appr = psql(
        `SELECT id FROM approvals WHERE task_id = :'tid'::uuid AND status::text = 'pending'`,
        { tid: taskId },
      )
        .split("\n")[0]
        ?.trim();
      if (appr && appr.length > 0) {
        await page.goto(`${UI_URL}/approvals/${appr}`, { waitUntil: "domcontentloaded" });
        const approve = page.getByRole("button", { name: /^Approve/ }).first();
        // auto-wait the actionability first: the detail card is client-fetched (the TC-N.20 race class)
        await expect(approve).toBeVisible({ timeout: 15_000 });
        await approve.click();
        await expect(page.getByText(/Approved — the task resumed/i).first()).toBeVisible({ timeout: 30_000 });
      }
      await openTask(page, taskId);
      const verifying = await page
        .getByText(/Verifying/)
        .first()
        .waitFor({ state: "visible", timeout: 5_000 })
        .then(() => true)
        .catch(() => false);
      if (verifying) break;
      await page.waitForTimeout(1000);
    }
    await waitBadge(page, taskId, /Verifying/, 120_000);
    // No stale overdue candidate: this task's marker must be absent BEFORE the shift, so the marker
    // wait below can only be satisfied by the transition this test's own clock shift causes.
    expect(
      psql(`SELECT verification_overdue_at IS NULL FROM tasks WHERE id = :'tid'::uuid`, { tid: taskId }).trim(),
    ).toBe("t");
    runSeed(["clock-shift", "--table", "tasks", "--id", taskId, "--column", "verifying_started_at", "--seconds", "130"]);
    // the janitor marks the overdue flag on its ~30s beat; the verifier stays down until it does
    const deadline = Date.now() + 120_000;
    for (;;) {
      await page.goto(`${UI_URL}/tasks/${taskId}`, { waitUntil: "domcontentloaded" });
      const marked = await page
        .getByText("Verification overdue")
        .waitFor({ state: "visible", timeout: 6_000 })
        .then(() => true)
        .catch(() => false);
      if (marked) break;
      if (Date.now() > deadline) throw new Error("the overdue marker never appeared after the threshold");
      await page.waitForTimeout(1000);
    }
    runSeed(["restart", "verifier"]);
    await waitBadge(page, taskId, /Succeeded/, 300_000); // never auto-failed or auto-promoted while stuck
  } finally {
    runSeed(["restart", "verifier"]);
  }
});

test("[TC-A.21#ui] a post-execution audit failure leaves the customer real and the UI says 'partially completed'", async ({ page }) => {
  test.setTimeout(420_000);
  runSeed(["cancel-live"]); // self-contained: never queue behind a leaked run on the profile slot
  seed("base"); // empty backend queue
  runSeed(["mock-reset"]); // "Beta Heating" must not collide with a row an earlier live run left in
  //                        the TARGET APP (separate DB; the zero-match guard fails the create at
  //                        validation otherwise — the same residue class as TC-7.16's step #6)
  runSeed(["script", "new"]);
  try {
    await loginOperator(page);
    const taskId = await submitFromUi(page, `${NEW_INSTRUCTION} (failure-states a21)`);
    await approveNextPending(page); // gate 1: the customer create executes — records exist from here on
    await waitBadge(page, taskId, /Awaiting approval/, 240_000); // gate 2: parked, nothing executing

    // install the audit write fault exactly around the next executed action (owner-side injection,
    // the same fpre pattern TC-18's failure-precedence suite uses)
    // The id rides as a psql variable bound into the trigger's WHEN clause (plain SQL — psql does
    // NOT interpolate inside the dollar-quoted body, so the predicate lives in the WHEN, not plpgsql).
    psql(
      `CREATE OR REPLACE FUNCTION public.bp_fpre_raise() RETURNS trigger LANGUAGE plpgsql AS $f$` +
        ` BEGIN RAISE EXCEPTION 'audit write blocked (TC-A.21#ui injection)'; RETURN NEW; END $f$;` +
        ` DROP TRIGGER IF EXISTS fpre_ui_a21 ON public.audit_events;` +
        ` CREATE TRIGGER fpre_ui_a21 BEFORE INSERT ON public.audit_events` +
        ` FOR EACH ROW WHEN (NEW.event_type = 'action.executed' AND NEW.task_id = :'tid'::uuid)` +
        ` EXECUTE FUNCTION public.bp_fpre_raise();`,
      { tid: taskId },
    );
    await approveNextPending(page); // gate 2 decision resumes the run; its first executed action trips the fault

    await waitBadge(page, taskId, /Failed/, 240_000);
    await expect(page.getByTestId("fr48-code")).toHaveText("AUDIT_WRITE_FAILED");
    await expect(page.getByText("Partially completed")).toBeVisible(); // status != SUCCEEDED and records > 0
    await expect(page.locator('[data-testid="step-list"] > li').filter({ hasText: /succeeded|outcome_unknown/ }).first()).toBeVisible();
    await expect(page.getByTestId("created-records").locator("li").first()).toBeVisible();
    // the customer row genuinely remains in the target app — the record-remains claim itself is owned by
    // TC-A.21's base legs (S7b); the UI part proves the console flags the partial run honestly.
  } finally {
    psql("DROP TRIGGER IF EXISTS fpre_ui_a21 ON public.audit_events; DROP FUNCTION IF EXISTS public.bp_fpre_raise();");
    runSeed(["script", "tracer_customer"]);
  }
});
