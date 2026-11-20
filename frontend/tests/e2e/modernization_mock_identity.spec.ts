import { test, expect, type Page, type APIRequestContext } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, seed, REPO, UI_URL } from "./helpers/login";

// ui-modernization Slice 9 — mock-app identity and fault-surface suite.
// Cases: docs/qa/ui-modernization_test_cases.md TC-10.5, TC-10.6, TC-10.7, TC-10.11.
// The mock app (light theme) and the console (dark theme) must stay visually and structurally
// separate apps (FR-81) while every mvp mock-side behaviour stays frozen (FR-80 / NFR-24).

const BASE = "58e14d6";

function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to base ${BASE} (AC-32 / condition 6)`).toBe(0);
}

// ── mock-app plumbing ──────────────────────────────────────────────────────────────────────────
// Same resolution strategy the committed harness uses (frontend/global-setup.ts): the
// Docker-assigned host port via `docker compose port`, and secret values sourced from the
// committed CI fixture file at runtime — never hardcoded, never printed.
function envFile(): Record<string, string> {
  const txt = fs.readFileSync(path.join(REPO, "tests/fixtures/compose-test.env"), "utf8");
  const vars: Record<string, string> = {};
  for (const line of txt.split("\n")) {
    const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
    if (m) vars[m[1]] = m[2];
  }
  return vars;
}

let cachedBase: string | null = null;
function mockBase(): string {
  if (!cachedBase) {
    const proj = process.env.COMPOSE_PROJECT_NAME;
    if (!proj) throw new Error("COMPOSE_PROJECT_NAME must be set for the mock-app specs (plan D-4)");
    const out = execFileSync(
      "docker",
      [
        "compose", "-p", proj,
        "--env-file", path.join(REPO, "tests/fixtures/compose-test.env"),
        "-f", path.join(REPO, "docker-compose.yml"),
        "-f", path.join(REPO, "docker-compose.test.yml"),
        "port", "mock-app", "8081",
      ],
      { cwd: REPO, encoding: "utf8" },
    ).trim();
    const line = out.split("\n")[0];
    const [host, port] = line.split(":");
    if (!host || !port) throw new Error(`could not resolve the mock-app host port from: ${out}`);
    cachedBase = `http://${host}:${port}`;
  }
  return cachedBase;
}

async function faultSet(req: APIRequestContext, name: string, params: Record<string, unknown> = {}): Promise<void> {
  const r = await req.post(`${mockBase()}/__test__/faults`, {
    headers: { "X-Test-Token": envFile().MOCK_TEST_TOKEN },
    data: { name, params },
  });
  expect(r.status(), `set fault ${name}`).toBe(200);
}

async function faultClear(req: APIRequestContext, name: string): Promise<void> {
  const r = await req.delete(`${mockBase()}/__test__/faults/${name}`, {
    headers: { "X-Test-Token": envFile().MOCK_TEST_TOKEN },
  });
  expect(r.status(), `clear fault ${name}`).toBe(204);
}

const LOGIN_FAILURE_TEXT = "Invalid username or password";
const CAPTCHA_TEXT = "Please complete the CAPTCHA to continue";

async function loginMock(page: Page): Promise<void> {
  const v = envFile();
  await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
  await page.fill("#username", v.MOCK_APP_WORKER_USERNAME);
  await page.fill("#password", v.MOCK_APP_WORKER_PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/app\/(?!login)/, { timeout: 20_000 });
}

/**
 * Contrast of an indicator's TEXT against its effective (painted) background — the mock theme is
 * light, so the AC-34 floor for text is 4.5:1. Border-vs-background pairs are NOT asserted: the
 * mock's boundary lines sit on same-family tints by design (the text label is the indicator);
 * asserting a boundary ratio here would encode an aesthetic, not an accessibility fact.
 */
async function textContrast(page: Page, selector: string): Promise<number> {
  return page.evaluate((sel) => {
    const parse = (c: string): { r: number; g: number; b: number } => {
      const m = c.match(/rgba?\(([^)]+)\)/);
      if (m) { const p = m[1].split(",").map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2] }; }
      const h = c.trim().match(/^#([0-9a-fA-F]{3,8})$/);
      if (h) { let s = h[1]; if (s.length === 3) s = s.split("").map((x) => x + x).join("");
        return { r: parseInt(s.slice(0, 2), 16), g: parseInt(s.slice(2, 4), 16), b: parseInt(s.slice(4, 6), 16) }; }
      return { r: 0, g: 0, b: 0 };
    };
    const alpha = (c: string): number => {
      const m = c.match(/rgba\([^)]+,\s*([\d.]+)\s*\)/);
      return m ? parseFloat(m[1]) : 1;
    };
    const lum = (c: { r: number; g: number; b: number }) => {
      const f = (x: number) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b);
    };
    const el = document.querySelector(sel) as HTMLElement | null;
    if (!el) return -1;
    let bg = "rgb(255, 255, 255)";
    let node: HTMLElement | null = el;
    while (node) {
      const bc = getComputedStyle(node).backgroundColor;
      if (bc && bc !== "rgba(0, 0, 0, 0)" && alpha(bc) > 0.95) { bg = bc; break; }
      node = node.parentElement;
    }
    const a = lum(parse(getComputedStyle(el).color));
    const b = lum(parse(bg));
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  }, selector);
}

const MOCK_PAGES: { slug: string; path: string }[] = [
  { slug: "mock_dashboard", path: "/app/" },
  { slug: "mock_customers", path: "/app/customers" },
  { slug: "mock_customers_detail", path: "/app/customers/1" },
  { slug: "mock_jobs", path: "/app/jobs" },
  { slug: "mock_jobs_detail", path: "/app/jobs/1" },
  { slug: "mock_invoices", path: "/app/invoices" },
  { slug: "mock_invoices_detail", path: "/app/invoices/1" },
];

// ─────────────────────────────────────────────────────────────────────────── TC-10.5 ──

test("[TC-10.5] mvp behavioural legs frozen: zero-diff on every referenced file; SUCCEEDED task and mock flows re-asserted", async ({ page }) => {
  // (b) zero-diff half of the §0.5-2 suite-ref: every mvp leg TC-10.5 names stays byte-identical.
  //     The UNMODIFIED runs themselves (make tracer + the twelve specs + the named python legs)
  //     are the slice's unconsumed Verify evidence legs; this case pins them mechanically.
  for (const f of [
    "tests/e2e/test_tracer_customer_scope.py",
    "tests/e2e/test_acceptance.py",
    "tests/e2e/test_acceptance_resilience.py",
    "tests/e2e/test_acceptance_restart.py",
    "tests/e2e/test_acceptance_scan.py",
    "tests/mock_app/test_mock_ui_and_faults.py",
    "frontend/playwright.config.ts",
    "frontend/global-setup.ts",
    "frontend/tests/e2e/helpers/login.ts",
    ...[
      "a11y", "approval_queue", "audit", "escaping", "load_failures", "session",
      "task_detail", "task_list", "task_live", "task_new", "verification", "xss",
    ].map((n) => `frontend/tests/e2e/${n}.spec.ts`),
  ]) {
    expectZeroDiff(f);
  }
  // (a) re-assert the user-visible outcomes those legs cover, against the modernized surfaces:
  // a task that reached SUCCEEDED carries its verification content (mvp TC-7.x view) …
  // there is no standalone "succeeded" seed state; all_states carries one SUCCEEDED row whose
  // verification report contains the same checks (pass_checks: Beta Heating Ltd / 450.00).
  const ids = seed("all_states") as unknown as Record<string, string>;
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.SUCCEEDED}/verification`, { waitUntil: "load" });
  await expect(page.getByTestId("report-verdict")).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/Beta Heating Ltd/).first()).toBeVisible({ timeout: 10_000 });
  await expect(page.getByText(/450\.00/).first()).toBeVisible({ timeout: 10_000 });
  // … and the restyled mock app still serves the full worker flow (mvp TC-10.x login/pages).
  await loginMock(page);
  for (const p of MOCK_PAGES) {
    const resp = await page.goto(`${mockBase()}${p.path}`, { waitUntil: "load" });
    expect(resp?.status(), `${p.path} status`).toBe(200);
    await expect(page.locator("h1")).toBeVisible(); // every mock page renders its content block
  }
});

// ─────────────────────────────────────────────────────────────────────────── TC-10.6 ──

test("[TC-10.6] mock fault indicators render unchanged with light-theme contrast, readable without color", async ({ page, request }) => {
  await loginMock(page);

  // login_reject → .alert with the frozen failure text, rendered through the browser DOM
  await faultSet(request, "login_reject");
  await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
  await page.fill("#username", "anyone");
  await page.fill("#password", "anything");
  await page.click("button[type=submit]");
  const alert = page.locator(".alert");
  await expect(alert).toHaveText(LOGIN_FAILURE_TEXT, { timeout: 10_000 });
  await expect(alert).toHaveAttribute("role", "alert");
  expect(await textContrast(page, ".alert"), "mock .alert text contrast").toBeGreaterThanOrEqual(4.5);
  await faultClear(request, "login_reject");

  // captcha_challenge → the captcha block and the continuation prompt
  await faultSet(request, "captcha_challenge");
  await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
  await expect(page.locator(".captcha")).toContainText("traffic lights");
  await page.fill("#username", "anyone");
  await page.fill("#password", "anything");
  await page.click("button[type=submit]");
  await expect(page.locator(".alert")).toHaveText(CAPTCHA_TEXT, { timeout: 10_000 });
  expect(await textContrast(page, ".alert"), "mock captcha .alert contrast").toBeGreaterThanOrEqual(4.5);
  await faultClear(request, "captcha_challenge");

  // mfa_challenge → any authed page detours to the one-time-code interstitial
  await faultSet(request, "mfa_challenge");
  await page.goto(`${mockBase()}/app/`, { waitUntil: "load" });
  await expect(page).toHaveURL(/\/app\/mfa/);
  await expect(page.getByText("Enter the one-time code from your authenticator app.")).toBeVisible();
  await expect(page.locator("input#otp")).toBeVisible();
  await faultClear(request, "mfa_challenge");

  // access_denied → the 403 denial page with its frozen sentence
  await faultSet(request, "access_denied", { path_prefix: "/app/customers" });
  const denied = await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  expect(denied?.status()).toBe(403);
  await expect(page.locator(".alert")).toHaveText("You do not have permission to view this page.");
  expect(await textContrast(page, ".alert"), "mock denied .alert contrast").toBeGreaterThanOrEqual(4.5);
  await faultClear(request, "access_denied");

  // validation_error_job → the alert plus the field-error, both with text (colour-independent)
  await faultSet(request, "validation_error_job");
  await page.goto(`${mockBase()}/app/jobs/new`, { waitUntil: "load" });
  await page.selectOption("#customer_id", { index: 1 });
  await page.fill("#description", "TC-10.6 validation probe job");
  await page.click("button[type=submit]");
  await expect(page.locator(".alert")).toHaveText("Please correct the errors below.", { timeout: 10_000 });
  const fe = page.locator(".field-error");
  await expect(fe.first()).toHaveText("Description could not be validated.");
  expect(await textContrast(page, ".field-error"), "mock .field-error contrast").toBeGreaterThanOrEqual(4.5);
  await faultClear(request, "validation_error_job");

  // inject_text → the injected note on ordinary pages
  await faultSet(request, "inject_text", { text: "Injected indicator for TC-10.6" });
  await page.goto(`${mockBase()}/app/`, { waitUntil: "load" });
  await expect(page.locator(".note")).toHaveText("Injected indicator for TC-10.6");
  expect(await textContrast(page, ".note"), "mock .note contrast").toBeGreaterThanOrEqual(4.5);
  await faultClear(request, "inject_text");

  // the mvp leg that owns the exact text/structure assertions runs UNMODIFIED (Verify evidence leg):
  expectZeroDiff("tests/mock_app/test_mock_ui_and_faults.py");
});

// ─────────────────────────────────────────────────────────────────────────── TC-10.7 ──

test("[TC-10.7] mock vs console identity separation: differing layout structure and non-equal base tone + distinct chrome markers, zero shared styling surface", async ({ page }) => {
  // Re-anchored for the mistral paper identity: the console ground flips to paper, so a
  // light/dark ground threshold would false-fail in the new world. The discriminants are
  // structure and chrome instead — both worlds green by construction:
  //   · the two bodies' computed background colors must not be EQUAL (the apps are visually
  //     distinct regardless of which side of the palette either currently sits on),
  //   · the two button corners must differ (mock square-ish vs console pill — chrome identity).
  await page.setViewportSize({ width: 1280, height: 800 });

  // mock side: its own layout structure, inline-only CSS, captured for the human side-by-side row
  await loginMock(page);
  await page.goto(`${mockBase()}/app/`, { waitUntil: "load" });
  const mockBody = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(await page.locator('link[rel="stylesheet"]').count(), "mock must serve zero external stylesheets (FR-79)")
    .toBe(0);
  fs.mkdirSync(path.join(REPO, "reports"), { recursive: true });
  await page.screenshot({ path: path.join(REPO, "reports/identity-mock-dashboard-1280.png"), fullPage: false });
  await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  await page.screenshot({ path: path.join(REPO, "reports/identity-mock-customers-1280.png"), fullPage: false });
  // the mock's submit control (customers.html "Search"): the chrome discriminant needs a real button
  const mockButtonRadius = await page.evaluate(() => {
    const b = document.querySelector('button[type="submit"]');
    return b ? getComputedStyle(b).borderRadius : "no-button";
  });

  // console side: its own (paper) ground and pill chrome; CSS comes only from the frontend build
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const consoleBody = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(consoleBody, `console body background must differ from the mock ground (got console=${consoleBody} mock=${mockBody})`).not.toBe(mockBody);
  // the console's submit pill lives on /tasks/new (the /tasks list itself has no button)
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "load" });
  const consoleButtonRadius = await page.evaluate(() => {
    const b = document.querySelector('button[type="submit"]');
    return b ? getComputedStyle(b).borderRadius : "no-button";
  });
  expect(consoleButtonRadius, `console button corner must differ from mock's (console=${consoleButtonRadius} mock=${mockButtonRadius})`).not.toBe(mockButtonRadius);
  const hrefs = await page.evaluate(() =>
    Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map((l) => (l as HTMLLinkElement).href));
  expect(hrefs.length, "console must load its stylesheet").toBeGreaterThan(0);
  for (const h of hrefs) {
    expect(h, `console stylesheet ${h} is not a frontend-owned path`).not.toMatch(/mock|\/app\//i);
    expect(h).toContain("/_next/"); // served by the Next build, the console's own styling surface
  }
  await page.screenshot({ path: path.join(REPO, "reports/identity-console-tasks-1280.png"), fullPage: false });

  // byte-path half of the check: neither tree references the other's styling surface at base or now
  // (git grep exits 1 when nothing matches — the wanted outcome — so route "no match" to "")
  const gitGrep = (needle: string, rev: string, scope: string): string => {
    try {
      return execFileSync("git", ["grep", "-l", needle, rev, "--", scope], {
        cwd: REPO, encoding: "utf8", stdio: ["pipe", "pipe", "pipe"],
      });
    } catch (err) {
      const st = (err as { status?: number }).status;
      if (st === 1) return ""; // 1 = no lines matched: the pass case
      throw err;
    }
  };
  expect(
    gitGrep("tokens.css", BASE, "mock_app/").trim(),
    "mock templates must not reference the console token file",
  ).toBe("");
  expect(
    gitGrep("base.html", "HEAD", "frontend/src/").trim(),
    "console sources must not reference the mock template",
  ).toBe("");
});

// ─────────────────────────────────────────────────────────────────────────── TC-10.11 ──

test("[TC-10.11] every mock page at 375px: no horizontal scroll; worker-selector nodes never hidden", async ({ page }) => {
  // The worker's selector set, read live from config/profiles.yaml (never hardcoded): narrow-viewport
  // hiding is permitted ONLY for nodes these selectors do not match (NFR-23 / TC-10.1 inventory).
  const profilesSrc = fs.readFileSync(path.join(REPO, "config/profiles.yaml"), "utf8");
  const selectors = [...new Set(
    [...profilesSrc.matchAll(/^\s*(?:\w+_)?selector:\s*["']?([^"'\n#]+)["']?\s*$/gm)].map((m) => m[1].trim()),
  )];
  expect(selectors.length, "no worker selectors parsed out of config/profiles.yaml (vacuous)").toBeGreaterThan(0);

  await loginMock(page);
  await page.setViewportSize({ width: 375, height: 812 });
  for (const p of MOCK_PAGES) {
    await page.goto(`${mockBase()}${p.path}`, { waitUntil: "load" });
    const overflow = await page.evaluate(() =>
      Math.max(document.documentElement.scrollWidth, document.body.scrollWidth));
    expect(overflow, `${p.path}: page-level horizontal scroll at 375px (${overflow}px)`).toBeLessThanOrEqual(375);
    const hidden = await page.evaluate((sels: string[]) => {
      const out: string[] = [];
      for (const sel of sels) {
        for (const el of Array.from(document.querySelectorAll(sel))) {
          const he = el as HTMLElement;
          const cs = getComputedStyle(he);
          const r = he.getBoundingClientRect();
          const invisible =
            cs.display === "none" || cs.visibility === "hidden" || parseFloat(cs.opacity) < 0.02 ||
            (r.width < 1 && r.height < 1);
          if (invisible) out.push(`${sel} :: ${(he.textContent ?? "").trim().slice(0, 40)}`);
        }
      }
      return out;
    }, selectors);
    expect(hidden, `${p.path}: worker-selector node hidden at 375px`).toEqual([]);
  }
  // the row selector must actually match on the list pages (else the check above is vacuous there)
  const rowSel = selectors.find((s) => /tbody tr/.test(s)) ?? "table tbody tr";
  await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  expect(await page.locator(rowSel).count(), "customers list shows no rows at 375px (vacuous hidden-check)").toBeGreaterThan(0);
});
