import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, seed, UI_URL, REPO } from "./helpers/login";

// Slice 5 — verification report view (ui-modernization). Cases: docs/qa/ui-modernization_test_cases.md
// §7 (TC-7.1…TC-7.6) plus TC-11.3. TC-7.2/7.3/7.5 are suite-reference cases (plan §0.5-2): they
// re-assert the named mvp facts against the modernized view AND assert zero-diff on
// frontend/tests/e2e/verification.spec.ts. TC-7.6's discrete token collides with the mvp spec's
// [TC-7.6] (verification.spec.ts:42) — per plan §0.5-3 this slice's coverage is satisfied ONLY by
// this file carrying the tag; the mvp file stays byte-identical.

/** Delay the first GET matching urlGlob (route intercept, per modernization_tracer.spec.ts). */
async function delayFirstGet(page: import("@playwright/test").Page, urlGlob: string, ms: number): Promise<void> {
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

/** Assert the referenced pre-existing spec files are byte-identical to base 58e14d6. */
function expectZeroDiff(files: string[]): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", "58e14d6", "--exit-code", "--", ...files], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${files.join(", ")} must be byte-identical to base 58e14d6 (NFR-24 / AC-32)`).toBe(0);
}

// No beforeEach hygiene needed: every named seed state runs the fixture's _reset() first
// (tests/fixtures/ui_seed.py), so profile slots are always free at each test's start.

test("[TC-7.1] a delayed report fetch shows the aria-busy skeleton, then the verdict swaps in instantly with no arrival animation", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  // park first so no earlier GET can consume the delayed "first GET" (tracer pattern)
  await page.goto("about:blank");
  await delayFirstGet(page, `**/api/tasks/${ids.succeeded}/verification*`, 3000);
  await page.goto(`${UI_URL}/tasks/${ids.succeeded}/verification`, { waitUntil: "domcontentloaded" });

  const skeleton = page.locator(".skeleton");
  await expect(skeleton.first()).toBeVisible();
  await expect(skeleton.first()).toHaveAttribute("aria-busy", "true");
  // no final content while pending — and a pending load never reads as empty or as a failure
  await expect(page.getByTestId("report-verdict")).toHaveCount(0);
  await expect(page.getByText(/no verification report yet/i)).toHaveCount(0);
  await expect(page.locator("tr.check-row")).toHaveCount(0);
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.locator("main [style]")).toHaveCount(0);

  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  // FR-73/NFR-20: nothing animates on arrival — no transition on the report card or its table
  const durations = await page.evaluate(() => {
    const card = document.querySelector('[data-testid="report-verdict"]')?.closest("section");
    const table = document.querySelector("table.grid");
    return [card, table].filter((el): el is Element => el !== null).map((el) => getComputedStyle(el).transitionDuration);
  });
  expect(durations.length).toBe(2);
  for (const d of durations) expect(d).toBe("0s");
});

test("[TC-7.2] mvp TC-22.1 facts hold on the restyled report table and its header goes sticky; verification.spec.ts zero-diff", async ({ page }) => {
  // Suite-reference case for mvp TC-22.1 (frontend/tests/e2e/verification.spec.ts): the same
  // user-visible outcome — every check renders with its record, status, expected and actual —
  // re-asserted against the modernized table, which now lives in the shared scroll utility with a
  // sticky header row (FR-72) so long reports keep their column labels while scrolling.
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.succeeded}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await expect(page.locator("tr.check-row")).toHaveCount(3);
  for (const rec of ["customer", "job", "invoice"]) {
    await expect(page.locator("tr.check-row").filter({ hasText: rec }).first()).toBeVisible();
  }
  await expect(page.locator("tr.check-row").filter({ hasText: "amount" }).first()).toContainText("450.00");
  await expect(page.getByTestId("safety-banner")).toHaveCount(0);
  // FR-72: the checks table scrolls with a sticky header on the raised surface
  const scroller = page.locator(".table-scroll").filter({ has: page.locator("table.grid") });
  await expect(scroller).toHaveCount(1);
  const sticky = await scroller.locator("table.grid th").first().evaluate((el) => {
    const cs = getComputedStyle(el);
    return { position: cs.position, background: cs.backgroundColor };
  });
  expect(sticky.position).toBe("sticky");
  expectZeroDiff(["frontend/tests/e2e/verification.spec.ts"]);
});

test("[TC-7.3] mvp TC-22.3 facts hold on the restyled view: the safety banner, the draft check and its attempts; verification.spec.ts zero-diff", async ({ page }) => {
  // Suite-reference case for mvp TC-22.3 (frontend/tests/e2e/verification.spec.ts): the same
  // user-visible outcome — a force-finalized invoice fails its draft check with both attempts
  // rendered and the safety banner alerting above the table — re-asserted against the modernized
  // view (FR-75: the banner is the error-rail surface, role=alert, never a styled notice).
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.tasks.VERIFICATION_FAILED}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification failed");
  await expect(page.getByTestId("safety-banner")).toContainText(/non-draft/i);
  await expect(page.getByTestId("safety-banner")).toHaveAttribute("role", "alert");
  const row = page.locator("tr.check-row").filter({ hasText: "status_draft" });
  await expect(row).toContainText("draft");
  await expect(row).toContainText("finalized");
  await expect(row.locator('[data-testid="attempt-row"]')).toHaveCount(2);
  await expect(page.getByText(/force-finalized/i).first()).toBeVisible();
  expectZeroDiff(["frontend/tests/e2e/verification.spec.ts"]);
});

test("[TC-7.4] a failed report fetch renders the FR-75 error with retry — the verdict reads unknown, never absent or empty", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  await page.route(`**/api/tasks/${ids.succeeded}/verification*`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ error: { code: "INTERNAL", message: "injected fault" } }),
        })
      : route.fallback(),
  );
  await page.goto(`${UI_URL}/tasks/${ids.succeeded}/verification`, { waitUntil: "domcontentloaded" });
  // the distinctness contract: failure copy is asserted here, the genuinely-absent copy and the
  // verdict element must NOT appear (load_failures.spec.ts asserts the mirror; this is the slice's
  // own positive assertion of the same separation)
  await expect(page.getByRole("alert").filter({ hasText: /verdict is unknown, not absent/i })).toBeVisible();
  await expect(page.locator(".error-state")).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCSS("border-left-width", "3px");
  await expect(page.getByTestId("report-verdict")).toHaveCount(0); // never an unknown verdict shown as one
  await expect(page.getByText(/no verification report yet/i)).toHaveCount(0); // never masquerades as empty
  await expect(page.locator("tr.check-row")).toHaveCount(0); // never a partially rendered table
  await expect(page.locator(".skeleton")).toHaveCount(0);
  // retry control: a state bump through the existing fetch path — no location.reload
  await page.unroute(`**/api/tasks/${ids.succeeded}/verification*`);
  await page.getByRole("button", { name: /^Retry$/ }).click();
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await expect(page.locator(".error-state")).toHaveCount(0);
  expect(page.url()).toContain(`/tasks/${ids.succeeded}/verification`);
});

test("[TC-7.5] mvp TC-22.4/TC-22.6 states stay DOM-distinct on the restyled view; verification.spec.ts zero-diff", async ({ page }) => {
  // Suite-reference case for mvp TC-22.4 (verification.spec.ts:51) and TC-22.6 (:63): the same
  // user-visible outcomes — passed verdict, pending panel with no check rows, and the genuinely
  // absent report copy — each rendered in its OWN DOM shape, none sharing the load-failure
  // fingerprint (no .error-state / role=alert anywhere on a healthy state).
  const ids = seed("all_states") as unknown as { SUCCEEDED: string; VERIFYING: string; RUNNING: string; FAILED_VERIFY: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.SUCCEEDED}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed");
  await expect(page.locator(".error-state")).toHaveCount(0);
  await page.goto(`${UI_URL}/tasks/${ids.VERIFYING}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toHaveText(/pending/i);
  await expect(page.locator("tr.check-row")).toHaveCount(0);
  await expect(page.locator(".error-state")).toHaveCount(0);
  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("No verification report yet.")).toBeVisible(); // exact mvp copy, untouched
  await expect(page.getByTestId("report-verdict")).toHaveCount(0);
  await expect(page.locator(".error-state")).toHaveCount(0);
  // TC-22.6: failed attempts render with their outcomes on the restyled rows
  await page.goto(`${UI_URL}/tasks/${ids.FAILED_VERIFY}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification failed");
  const row = page.locator("tr.check-row").filter({ hasText: "invoice" });
  await expect(row.locator('[data-testid="attempt-row"]')).toContainText(/not found/i);
  expectZeroDiff(["frontend/tests/e2e/verification.spec.ts"]);
});

test("[TC-7.6] visible-whitespace markers and the monochrome mismatch highlight render on the restyled check rows; verification.spec.ts zero-diff", async ({ page }) => {
  // Plan §0.5-3: the discrete [TC-7.6] token belongs to THIS spec; the mvp spec's same-named case
  // (verification.spec.ts:42) stays byte-identical and is not the S5 coverage input.
  const ids = seed("report_whitespace") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}/verification`, { waitUntil: "domcontentloaded" });
  const row = page.locator("tr.check-row").filter({ hasText: "customer" });
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("Beta⇥Heating");
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("·Ltd·");
  await expect(row.locator('[data-testid="check-actual"]')).toContainText("⍽");
  expect(await page.locator(".ws-marker").count()).toBeGreaterThanOrEqual(6);
  // markers are monochrome (the muted token), never decorative color — re-anchored from the
  // graphite literal rgb(154,161,173) to a browser probe of --on-surface-muted (declared
  // characterization: green in both identity worlds; the ink identity itself is mistral_identity's leg)
  const mutedRgb = await page.evaluate(() => {
    const s = document.createElement("span");
    s.style.color = "var(--on-surface-muted)";
    document.body.appendChild(s);
    const rgb = getComputedStyle(s).color;
    s.remove();
    return rgb;
  });
  await expect(page.locator(".ws-marker").first()).toHaveCSS("color", mutedRgb);
  expectZeroDiff(["frontend/tests/e2e/verification.spec.ts"]);
});

test("[TC-11.3] server-stated 409 pending / 404 absent states render their specific treatment on the report page — the generic FR-75 error never overwrites them", async ({ page }) => {
  // single seed: every named state runs ui_seed's _reset() first, so seeding "base" afterwards
  // would wipe these rows. The genuinely-absent leg rides the RUNNING row, as the mvp spec's
  // TC-22.5 does. Note the alert discipline: the root Announcer live region (Announcer.tsx) is
  // always present in the DOM and can carry alert tone from navigation announcements — so the
  // "never the failure surface" checks pair the .error-state rail (absent) with the FR-75 COPY
  // being absent, never a raw getByRole("alert") count.
  const ids = seed("all_states") as unknown as { RUNNING: string; VERIFYING: string; SUCCEEDED: string };
  const missing = "00000000-0000-0000-0000-000000000000";
  await loginOperator(page);
  // a genuinely-absent report (non-terminal task): the copy, never the failure surface
  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("No verification report yet.")).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: /verdict is unknown|could not load/i })).toHaveCount(0);
  // a live 409 VERIFICATION_PENDING: the pending panel keeps data-testid report-verdict
  await page.goto(`${UI_URL}/tasks/${ids.VERIFYING}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByTestId("report-verdict")).toContainText(/pending/i);
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: /verdict is unknown|could not load/i })).toHaveCount(0);
  // a 404 on the report of a SUCCEEDED task (server-stated "no report"): absent copy, not an error
  await page.route(`**/api/tasks/${ids.SUCCEEDED}/verification*`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({ status: 404, contentType: "application/json", body: JSON.stringify({ error: { code: "NOT_FOUND", message: "gone" } }) })
      : route.fallback(),
  );
  await page.goto(`${UI_URL}/tasks/${ids.SUCCEEDED}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("No verification report yet.")).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  await page.unroute(`**/api/tasks/${ids.SUCCEEDED}/verification*`);
  // an unknown task id: the specific not-found treatment, never the generic error state
  await page.goto(`${UI_URL}/tasks/${missing}/verification`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText(/task not found/i)).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.getByRole("alert").filter({ hasText: /verdict is unknown|could not load/i })).toHaveCount(0);
});
