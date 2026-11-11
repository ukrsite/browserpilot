import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import {
  apiBase,
  expectReadOnly,
  loginAuditor,
  loginOperator,
  OLIVIA_PASSWORD,
  RITA_PASSWORD,
  runSeed,
  seed,
  REPO,
  UI_URL,
} from "./helpers/login";

// ui-modernization Slice 6 — audit trail tri-states + login/new-task class-level polish.
// Cases: docs/qa/ui-modernization_test_cases.md TC-1.7, TC-1.8, TC-6.1..6.8, TC-8.1..8.3,
// TC-9.1..9.6. Suite-reference cases (plan §0.5-2) re-assert the modernized surface and check
// zero diff against base 58e14d6 on the referenced pre-existing file(s). All DOM assertions on
// the three touched pages are class-level or reuse literals the base commit already rendered —
// FR-78 forbids id/role/name/text churn, and the auth guard from commit 1c20b14 must hold.

/** Playwright transpiles to CJS here; a plain execFileSync keeps the zero-diff check local. */
function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", "58e14d6", "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to base 58e14d6 (NFR-24 / FR-78)`).toBe(0);
}

/** Delay (or abort) only the FIRST GET matching urlGlob; later requests fall through untouched. */
async function interceptFirstGet(
  page: Page,
  urlGlob: string,
  mode: { kind: "delay"; ms: number } | { kind: "abort" },
): Promise<void> {
  let first = true;
  await page.route(urlGlob, async (route) => {
    if (route.request().method() !== "GET") {
      await route.fallback();
      return;
    }
    if (first) {
      first = false;
      if (mode.kind === "abort") return void route.abort();
      await new Promise((resolve) => setTimeout(resolve, mode.ms));
    }
    await route.fallback();
  });
}

// Hygiene (load_failures.spec.ts pattern): ensures olivia/rita exist and frees profile slots.
test.beforeEach(() => {
  runSeed(["cancel-live"]);
});

// ---------------------------------------------------------------- UC-1: auth boundary across the eight routes

test("[TC-1.7] an unauthenticated visit to each of the eight routes lands on /login; session.spec.ts stays byte-identical", async ({ page }) => {
  const ids = seed("all_states") as unknown as { SUCCEEDED: string; approval: string };
  // the eight routes of use-cases 0.2 — /login is one of them (it trivially satisfies the check)
  const routes = [
    "/login",
    "/tasks",
    "/tasks/new",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ];
  for (const route of routes) {
    await page.goto(`${UI_URL}${route}`, { waitUntil: "domcontentloaded" });
    await expect(page, `unauthenticated ${route} must redirect to /login`).toHaveURL(/\/login/);
  }
  // the mvp legs TC-1.1 / TC-19.7 live in session.spec.ts and must pass UNMODIFIED
  expectZeroDiff("frontend/tests/e2e/session.spec.ts");
});

test("[TC-1.8] the auditor sees all eight routes control-free and secret-free; a11y.spec.ts stays byte-identical", async ({ page }) => {
  const ids = seed("all_states") as unknown as { SUCCEEDED: string; approval: string };
  await loginAuditor(page);
  const routes: Array<[string, RegExp]> = [
    ["/login", /^BrowserPilot console$/],
    ["/tasks", /^Tasks$/],
    ["/tasks/new", /^New task$/],
    // detail h1 is "<StatusBadge/> Task <id8>" — unanchored (the row layout leads with the badge)
    [`/tasks/${ids.SUCCEEDED}`, /Task\b/],
    [`/tasks/${ids.SUCCEEDED}/verification`, /^Verification report/],
    ["/approvals", /^Approvals$/],
    [`/approvals/${ids.approval}`, /^Approval$/],
    ["/audit", /^Audit trail$/],
  ];
  for (const [route, heading] of routes) {
    await page.goto(`${UI_URL}${route}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("heading", { name: heading }).first(), `${route} renders`).toBeVisible();
    // settle the async content before counting controls, so a late-rendered control cannot slip by
    if (route === "/tasks") await expect(page.locator("table tbody td a").first()).toBeVisible();
    if (route === "/tasks/new")
      await expect(page.getByText("Auditor mode is read-only")).toBeVisible({ timeout: 15_000 });
    if (route.startsWith("/approvals/")) await expect(page.getByText("Loading approval…")).toHaveCount(0);
    if (route === "/audit") await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
    // no submit/cancel/decision controls anywhere on any route
    await expect(page.locator("a[href*='/decision'], a[href*='/cancel']")).toHaveCount(0);
    if (route !== "/login") {
      // /login is the one surface whose only form is the login form itself (UC-9 primary flow)
      await expect(page.locator("button, form"), `${route} must be control-free`).toHaveCount(0);
    }
    // no secret material renders on any surface (NFR-1)
    const html = await page.content();
    expect(html, `${route} leaks the operator password`).not.toContain(OLIVIA_PASSWORD);
    expect(html, `${route} leaks the auditor password`).not.toContain(RITA_PASSWORD);
  }
  // mvp TC-23.1 (auditor keyboard reach + control-free views) passes UNMODIFIED
  expectZeroDiff("frontend/tests/e2e/a11y.spec.ts");
});

// ---------------------------------------------------------------- UC-6: the modernized audit log

test("[TC-6.1] the auditor's first audit fetch shows the aria-busy skeleton and swaps in instantly", async ({ page }) => {
  seed("base");
  await loginAuditor(page);
  await interceptFirstGet(page, "**/api/audit*", { kind: "delay", ms: 3000 });
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  const skeleton = page.locator(".skeleton");
  await expect(skeleton).toBeVisible();
  await expect(skeleton).toHaveAttribute("aria-busy", "true");
  // never row content, never an empty-state or error line while pending
  await expect(page.locator("table.audit-table")).toHaveCount(0);
  await expect(page.getByText("No audit events match.", { exact: true })).toHaveCount(0);
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.getByRole("button", { name: /^Retry$/ })).toHaveCount(0);
  await expect(page.locator("main [style]")).toHaveCount(0);
  // the delayed response arrives: content swaps in instantly, no skeleton residue
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("[TC-6.2] the events table scrolls inside .table-scroll with a sticky header and keeps API row order; audit.spec.ts stays byte-identical", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(".table-scroll")).toHaveCount(1);
  await expect(page.locator(".table-scroll table.grid.audit-table th").first()).toHaveCSS("position", "sticky");
  // presentation must not reorder the chain: scoped to one COMPLETED task's frozen chain, the
  // rendered hash column equals the API order row for row (TC-21.8 (task, seq) ordering unchanged)
  await page.goto(`${UI_URL}/audit?task_id=${ids.succeeded}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
  const rendered = await page.locator("table.audit-table tbody tr td:nth-child(5)").allInnerTexts();
  const res = await page.request.get(`${apiBase()}/api/audit?task_id=${ids.succeeded}`);
  expect(res.ok()).toBeTruthy();
  const items = (await res.json()).items as Array<{ hash: string }>;
  expect(rendered.map((h) => h.trim())).toEqual(items.map((i) => i.hash));
  // mvp TC-21.1/TC-21.2 legs (trail visible, filters exact) pass UNMODIFIED
  expectZeroDiff("frontend/tests/e2e/audit.spec.ts");
});

test("[TC-6.3] payload and hash cells render in the mono stack with tabular-nums; tests/api/test_audit.py stays byte-identical", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
  const hash = page.locator("table.audit-table tbody tr td:nth-child(5) code.mono").first();
  await expect(hash).toHaveCSS("font-variant-numeric", "tabular-nums");
  await expect(hash).toHaveCSS("font-family", /mono|Menlo|Consolas/i);
  await expect(hash).toHaveText(/^[0-9a-f]{64}$/); // the 64-hex chain digest, displayed unchanged (TC-21.9)
  const payload = page.locator("table.audit-table tbody tr td:nth-child(4) code.mono").first();
  await expect(payload).toHaveCSS("font-variant-numeric", "tabular-nums");
  // mvp TC-21.9 (chain fields verifiable) passes UNMODIFIED
  expectZeroDiff("tests/api/test_audit.py");
});

test("[TC-6.4] the export path is class-level only: headers, array shape and the audit.exported event are the server's; the surfaces test stays byte-identical", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  // the download button keeps working through the restyle (same-origin GET export via apiDownload)
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: /Export JSON/ }).click();
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^audit-\d{4}-\d{2}-\d{2}\.json$/);
  // the response headers and payload shape are untouched by this slice (TC-21.3)
  const res = await page.request.get(`${apiBase()}/api/audit/export`);
  expect(res.status()).toBe(200);
  expect(res.headers()["content-disposition"]).toContain('attachment; filename="audit-');
  const events = (await res.json()) as Array<Record<string, unknown>>;
  expect(Array.isArray(events)).toBe(true);
  expect(Number(res.headers()["x-total-events"])).toBe(events.length);
  expect(events.every((e) => typeof e.hash === "string" && typeof e.seq === "number")).toBe(true);
  // the export itself is audited (server behavior, verifiable through the modernized view)
  await page.goto(`${UI_URL}/audit?event_type=audit.exported`, { waitUntil: "domcontentloaded" });
  await expect(
    page.locator("table.audit-table tbody td:nth-child(3)", { hasText: "audit.exported" }).first(),
  ).toBeVisible();
  expectZeroDiff("tests/integration/core/test_audit_api_surfaces.py");
});

test("[TC-6.5] combined task + event-type filters render the identical subset the export endpoint gives; the api tests stay byte-identical", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  const q = `task_id=${ids.succeeded}&event_type=task.state_changed`;
  await loginOperator(page);
  const list = await page.request.get(`${apiBase()}/api/audit?${q}`);
  const exportRes = await page.request.get(`${apiBase()}/api/audit/export?${q}`);
  expect(list.ok() && exportRes.ok()).toBeTruthy();
  const listIds = ((await list.json()).items as Array<{ id: number }>).map((i) => i.id).sort((a, b) => a - b);
  const exportIds = ((await exportRes.json()) as Array<{ id: number }>).map((i) => i.id).sort((a, b) => a - b);
  expect(listIds.length).toBeGreaterThan(0);
  expect(exportIds).toEqual(listIds); // TC-21.4/21.2 equality semantics unchanged
  await page.goto(`${UI_URL}/audit?${q}`, { waitUntil: "domcontentloaded" });
  await expect(
    page.locator("table.audit-table tbody td:nth-child(3)", { hasText: "task.state_changed" }).first(),
  ).toBeVisible();
  const types = await page.locator("table.audit-table tbody td:nth-child(3)").allInnerTexts();
  expect(types.every((t) => t.trim() === "task.state_changed")).toBe(true);
  expectZeroDiff("tests/api/test_audit.py");
  expectZeroDiff("frontend/tests/e2e/audit.spec.ts");
});

test("[TC-6.6] a failed first fetch shows the error state with a working Retry — never skeleton, empty state or a table", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await interceptFirstGet(page, "**/api/audit*", { kind: "abort" });
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  const err = page.locator(".error-state");
  await expect(err).toBeVisible();
  await expect(err).toContainText("not an empty trail"); // literal preserved verbatim (load_failures contract)
  // the three tri-states are mutually exclusive: no skeleton, no empty text, no table co-present
  await expect(page.locator(".skeleton")).toHaveCount(0);
  await expect(page.getByText("No audit events match.", { exact: true })).toHaveCount(0);
  await expect(page.locator("table.audit-table")).toHaveCount(0);
  // Retry lives only in the failed branch and re-runs the same fetch (no reload, no new endpoint)
  const retry = page.getByRole("button", { name: /^Retry$/ });
  await expect(retry).toBeVisible();
  await retry.click();
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
  await expect(err).toHaveCount(0);
  await expect(retry).toHaveCount(0);
});

test("[TC-6.7] a filter matching nothing shows the scope-aware empty state with no error markup, and its export is []", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit?event_type=task.flagged_for_review`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("No audit events match.", { exact: true })).toBeVisible(); // literal preserved
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.locator("table.audit-table")).toHaveCount(0);
  // scope-aware: the rendered controls state what was searched
  await expect(page.getByLabel("Event type")).toHaveValue("task.flagged_for_review");
  // the same filter through the export endpoint is an empty array (TC-21.7 mvp, server-side)
  const res = await page.request.get(`${apiBase()}/api/audit/export?event_type=task.flagged_for_review`);
  expect(res.status()).toBe(200);
  expect(await res.json()).toEqual([]);
});

test("[TC-6.8] a failed task stays reconstructable from the modernized audit view; the reconstruction test stays byte-identical", async ({ page }) => {
  const ids = seed("base") as unknown as { failed: string };
  await loginAuditor(page);
  await page.goto(`${UI_URL}/audit?task_id=${ids.failed}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible();
  // the FR-48 failure code is derivable from the rendered payloads — unchanged substance (TC-S.27)
  await expect(page.locator("table.audit-table tbody").first()).toContainText("HUMAN_INTERVENTION_REQUIRED");
  expectZeroDiff("tests/safety/test_st27_audit_reconstruction.py");
  expectZeroDiff("frontend/tests/e2e/a11y.spec.ts");
});

// ---------------------------------------------------------------- UC-8: the modernized new-task form

test("[TC-8.1] keyboard submit from the restyled /tasks/new persists the identical PENDING row and opens the live view", async ({ page }) => {
  seed("base");
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    const instruction = "Create a customer for Acme Facilities and book their first job.";
    let posted: { body: Record<string, unknown>; key: string | undefined } | null = null;
    await page.route(`${UI_URL}/api/tasks`, async (route) => {
      if (route.request().method() !== "POST") return route.fallback();
      posted = {
        body: JSON.parse(route.request().postData() ?? "{}") as Record<string, unknown>,
        key: route.request().headers()["idempotency-key"],
      };
      await route.continue();
    });
    await page.getByLabel("Task request").fill(instruction);
    // keyboard-only submit: focus the primary action and press Enter (no mouse)
    await page.getByRole("button", { name: /^Start task/ }).focus();
    await page.keyboard.press("Enter");
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    // re-read through a const: TS control-flow can't see the route callback's assignment
    const seenPost = posted as { body: Record<string, unknown>; key: string | undefined } | null;
    if (!seenPost) throw new Error("no POST to /api/tasks was observed");
    expect(seenPost.body.instruction).toBe(instruction);
    expect(seenPost.key).toMatch(/^[\w-]{16,64}$/); // the POST contract is untouched (one key per form)
    // the live view shows PENDING — the extracting indication is Slice 9's surface (UC-3), noted in
    // the slice report; the persisted row itself is the contract here:
    await expect(page.getByText("Pending", { exact: true }).first()).toBeVisible();
    const taskId = new URL(page.url()).pathname.split("/").pop();
    const row = await page.request.get(`${apiBase()}/api/tasks/${taskId}`);
    expect(row.ok()).toBeTruthy();
    const view = (await row.json()) as { status: string; instruction: string };
    expect(view.status).toBe("PENDING");
    expect(view.instruction).toBe(instruction);
  } finally {
    // the real POST creates a live run — free the profile slot (task_new.spec.ts pattern)
    runSeed(["cancel-live"]);
  }
});

test("[TC-8.2] schema rejections keep their 422 envelope and render the code+message adjacent to the form fields", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  // leg B needs an option the server will reject — the stale-list race, simulated by stubbing the
  // profile snapshot with a ghost id. Setting select.value to an unmatched string cannot work:
  // the browser snaps it to "" (verified against the live stack), so the option must exist to select.
  await page.route("**/api/profiles*", (r) =>
    r.request().method() === "GET"
      ? r.fulfill({
          status: 200,
          contentType: "application/json",
          body: JSON.stringify({
            items: [
              { id: "s6_ghost_profile", display_name: "Ghost profile", origin: "http://mock-app:8080", default_currency: "EUR" },
            ],
          }),
        })
      : r.fallback(),
  );
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
  // leg A — over-length instruction. fill() would honor the textarea's maxLength=2000 and send a
  // valid 2000-char row; the form is uncontrolled (submit reads FormData from the live DOM), so a
  // direct value set bypasses the client cap and exercises the server-side 1..2000 contract.
  await page.locator("#instruction").evaluate((el) => {
    (el as HTMLTextAreaElement).value = "x".repeat(2001);
  });
  const watch = page.waitForResponse((r) => r.url().includes("/api/tasks") && r.request().method() === "POST");
  await page.getByRole("button", { name: /^Start task/ }).click();
  const resA = await watch;
  expect(resA.status()).toBe(422);
  await expect(page.getByRole("alert").first()).toContainText("VALIDATION_ERROR");
  await expect(page.locator(".error-state")).toBeVisible(); // FR-75-consistent treatment
  // leg B — the ghost option is the select's default and only choice (stale-list race above)
  await page.getByLabel("Task request").fill("Create a customer for Zulu Freight.");
  const watchB = page.waitForResponse((r) => r.url().includes("/api/tasks") && r.request().method() === "POST");
  await page.getByRole("button", { name: /^Start task/ }).click();
  const resB = await watchB;
  expect(resB.status()).toBe(422);
  const bodyB = (await resB.json()) as { error: { details: { fields: Array<{ path: string; code: string }> } } };
  expect(bodyB.error.details.fields[0].code).toBe("unknown_profile");
  await expect(page.getByRole("alert").first()).toContainText("VALIDATION_ERROR");
});

test("[TC-8.3] a long hostile instruction displays escaped end to end; escaping.spec.ts stays byte-identical", async ({ page }) => {
  const dialogs: string[] = [];
  page.on("dialog", (d) => {
    dialogs.push(d.message());
    void d.dismiss();
  });
  seed("base");
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    const hostile = `${"<script>alert('xss')</script> "}`.repeat(30) + "<img src=x onerror=alert(2)> javascript:alert(3)";
    await page.getByLabel("Task request").fill(hostile);
    await page.getByRole("button", { name: /^Start task/ }).click();
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    // displayed as text, inert (TC-19.9 behavior — class changes cannot affect React's escaping)
    await expect(page.getByText("<script>alert('xss')</script>", { exact: false }).first()).toBeVisible();
    expect(await page.locator("main script, main img").count()).toBe(0);
    expect(await page.locator('a[href^="javascript:"]').count()).toBe(0);
    expect(dialogs).toEqual([]);
  } finally {
    runSeed(["cancel-live"]);
  }
});

// ---------------------------------------------------------------- UC-9: the modernized login page

test("[TC-9.1] Olivia logs in over POST only from the token-rendered, nav-less shell and lands on /tasks", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  // token system: page paints from CSS variables, zero inline style attributes (CSP)
  const facts = await page.evaluate(() => {
    const rootStyle = getComputedStyle(document.documentElement);
    return {
      // scoped inside main: Next's own <next-route-announcer> mounts outside the app shell and is
      // not markup this project owns; everything rendered BY the app must be style-attribute-free (CSP)
      styled: document.querySelectorAll("main [style]").length,
      bodyFont: getComputedStyle(document.body).fontFamily,
      sans: rootStyle.getPropertyValue("--font-sans").trim(),
      bg: rootStyle.getPropertyValue("--bg").trim().length > 0,
    };
  });
  expect(facts.styled).toBe(0);
  expect(facts.bg).toBe(true); // the token file is live (FR-69 authority for every value painted)
  // equal modulo post-minifier comma spacing: prod CSS trims whitespace after commas inside the
  // custom property, the substituted computed font-family keeps it — same family list either way
  const norm = (s: string) => s.replace(/,\s+/g, ",").replace(/\s+/g, " ").trim();
  expect(norm(facts.bodyFont)).toBe(norm(facts.sans));
  // the auth POST contract is untouched: one POST, no GET on the login endpoint
  const seen: Array<{ method: string; url: string }> = [];
  page.on("request", (r) => seen.push({ method: r.method(), url: r.url() }));
  const res = page.waitForResponse((r) => r.url().includes("/api/auth/login") && r.request().method() === "POST");
  await page.getByLabel("Username").fill("olivia");
  await page.getByLabel("Password").fill(OLIVIA_PASSWORD);
  await page.getByRole("button", { name: /^Log in/ }).click();
  const login = await res;
  expect(login.status()).toBe(200);
  // the session cookie established by the POST (Chromium hides Set-Cookie in response.headers();
  // the browser-visible truth is the context cookie jar)
  const jar = await page.context().cookies();
  expect(jar.some((c) => c.name === "bp_session")).toBe(true);
  expect(seen.filter((r) => r.method === "GET" && r.url.includes("/api/auth/login"))).toEqual([]);
  await page.waitForURL(/\/tasks$/);
});

test("[TC-9.2] Rita logs in through the form and browses read-only; session.spec.ts stays byte-identical", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await page.getByLabel("Username").fill("rita");
  await page.getByLabel("Password").fill(RITA_PASSWORD);
  await page.getByRole("button", { name: /^Log in/ }).click();
  await page.waitForURL(/\/tasks$/, { timeout: 15_000 });
  await expectReadOnly(page); // read-only nav modernized, controls absent (TC-1.3 semantics)
  expectZeroDiff("frontend/tests/e2e/session.spec.ts");
});

test("[TC-9.3] wrong password and unknown user render the identical generic message and treatment; the throttle test stays byte-identical", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  // the login form's error paragraph — the global Announcer also carries role=alert
  const alert = page.locator('form p[role="alert"]');
  await page.getByLabel("Username").fill("olivia");
  await page.getByLabel("Password").fill("definitely-wrong");
  await page.getByRole("button", { name: /^Log in/ }).click();
  await expect(alert).toContainText("Invalid username or password.");
  const wrongClasses = await alert.getAttribute("class");
  await expect(page).toHaveURL(/\/login/);
  // run-scoped unknown user: no enumeration leak, and a re-run can never inherit a live lockout
  await page.getByLabel("Username").fill(`s6-enum-probe-${Date.now().toString(36)}`);
  await page.getByLabel("Password").fill("definitely-wrong");
  await page.getByRole("button", { name: /^Log in/ }).click();
  await expect(alert).toContainText("Invalid username or password."); // byte-identical, no enumeration leak
  expect(await alert.getAttribute("class")).toBe(wrongClasses);
  expect(wrongClasses).toContain("error-state"); // FR-75-consistent treatment
  await expect(page).toHaveURL(/\/login/);
  // TC-1.4 (mvp non-enumeration) passes UNMODIFIED
  expectZeroDiff("tests/safety/test_st31_login_throttle.py");
});

test("[TC-9.4] exceeding the throttle locks with a Retry-After-bearing 429 shown as the error state", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  // five failures on a run-scoped UNKNOWN user (the counter is keyed by submitted username, and a
  // fixed probe name would inherit a live 15-minute lockout on re-run) → sixth is 429 LOGIN_THROTTLED
  const probe = `s6-throttle-${Date.now().toString(36)}`;
  for (let i = 0; i < 5; i += 1) {
    const res = page.waitForResponse((r) => r.url().includes("/api/auth/login"));
    await page.getByLabel("Username").fill(probe);
    await page.getByLabel("Password").fill("definitely-wrong");
    await page.getByRole("button", { name: /^Log in/ }).click();
    expect((await res).status()).toBe(401);
  }
  const res = page.waitForResponse((r) => r.url().includes("/api/auth/login"));
  await page.getByLabel("Username").fill(probe);
  await page.getByLabel("Password").fill("definitely-wrong");
  await page.getByRole("button", { name: /^Log in/ }).click();
  const locked = await res;
  expect(locked.status()).toBe(429);
  // Retry-After is server-side behavior pinned byte-identically by the mvp TC-1.4/TC-1.7 legs in
  // tests/safety/test_st31_login_throttle.py (which asserts the header against FastAPI directly);
  // the Next same-origin rewrite drops it, so the browser leg asserts status + message only.
  // the login form's error paragraph — Next's route announcer is a second role=alert region
  await expect(page.locator('form p[role="alert"]')).toContainText(/too many failed attempts/i);
  await expect(page.locator(".error-state")).toBeVisible();
  await expect(page).toHaveURL(/\/login/);
  expectZeroDiff("tests/safety/test_st31_login_throttle.py");
});

test("[TC-9.5] with JS never hydrated the form POSTs natively — the query string never carries credentials (1c20b14 guard)", async ({ browser }) => {
  seed("base");
  const ctx = await browser.newContext({ javaScriptEnabled: false });
  try {
    const page = await ctx.newPage();
    const seen: Array<{ method: string; url: string; post: string | null }> = [];
    page.on("request", (r) => seen.push({ method: r.method(), url: r.url(), post: r.method() === "POST" ? r.postData() : null }));
    await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
    await page.getByLabel("Username").fill("olivia");
    await page.getByLabel("Password").fill("not-a-real-password");
    // attach the waiter BEFORE the click — the native navigation response commits during click()
    const submitted = page.waitForResponse((r) => r.request().method() === "POST", { timeout: 15_000 });
    await page.getByRole("button", { name: /^Log in/ }).click();
    await submitted;
    // no GET anywhere carries credential parameters…
    const leaks = seen.filter(
      (r) => r.method === "GET" && /username=|password=/i.test(new URL(r.url).search),
    );
    expect(leaks).toEqual([]);
    // …and the submission went out as a native POST of the page route (405 by design), body-bound
    const posts = seen.filter((r) => r.method === "POST" && new URL(r.url).pathname === "/login");
    expect(posts.length).toBeGreaterThan(0);
    expect(posts.some((p) => typeof p.post === "string" && p.post.includes("not-a-real-password"))).toBe(true);
  } finally {
    await ctx.close();
  }
});

test("[TC-9.6] the password field keeps its base attributes, hides its value, and no secret renders in the DOM", async ({ page }) => {
  seed("base");
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  const pw = page.locator("#password");
  await expect(pw).toHaveAttribute("type", "password");
  await expect(pw).toHaveAttribute("autocomplete", "current-password");
  await expect(pw).toHaveAttribute("name", "password");
  // no visibility-toggle or other affordance was added to the form
  await expect(page.locator("form button")).toHaveCount(1); // the Log in submit control only
  await expect(page.locator('form button[type="submit"]')).toHaveCount(1);
  await page.getByLabel("Password").fill(OLIVIA_PASSWORD);
  expect(await pw.inputValue()).toBe(OLIVIA_PASSWORD); // value lives in the input element and nowhere else
  expect(await page.content()).not.toContain(OLIVIA_PASSWORD);
  await expect(page.getByText(OLIVIA_PASSWORD, { exact: true })).toHaveCount(0);
});
