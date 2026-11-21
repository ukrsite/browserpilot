// mistral-redesign Slice 6 — mock-app warm-paper restyle legs (QA TC-7.1, TC-7.4, TC-7.6, TC-7.8,
// TC-7.9). The mock app is restyled inside base.html's single <style> block only (the unit guards in
// tests/unit/mock_freeze_guards.test.ts prove the freeze); these legs prove the NEW identity is
// visible and that the pages still function.
//
// Serialization doctrine: color facts are read in the browser (computed style) and classified by a
// small local rgb helper for range checks only. No .mjs tool imported (tsconfig allowJs:false).
//
// Red discipline: every assertion on the warm-paper ground fails against the cool-grey base
// (#eef1f4); structural carry-forwards are marked `// characterization:` and are green at base.
import { test, expect, type APIRequestContext, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, REPO, UI_URL } from "./helpers/login";

const BASE = "726ed3f";

// ── mock-app plumbing (same docker-port resolution as modernization_mock_identity.spec.ts, plan D-4)
function composeEnv(): Record<string, string> {
  const txt = fs.readFileSync(path.join(REPO, "tests/fixtures/compose-test.env"), "utf8");
  const vars: Record<string, string> = {};
  for (const line of txt.split("\n")) {
    const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
    if (m) vars[m[1]!] = m[2]!;
  }
  return vars;
}
let cachedMock: string | null = null;
function mockBase(): string {
  if (!cachedMock) {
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
    const [host, port] = out.split("\n")[0]!.split(":");
    if (!host || !port) throw new Error(`could not resolve the mock-app host port from: ${out}`);
    cachedMock = `http://${host}:${port}`;
  }
  return cachedMock;
}
async function loginMock(page: Page): Promise<void> {
  const v = composeEnv();
  await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
  await page.fill("#username", v.MOCK_APP_WORKER_USERNAME!);
  await page.fill("#password", v.MOCK_APP_WORKER_PASSWORD!);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/app\/(?!login)/, { timeout: 20_000 });
}
async function faultSet(req: APIRequestContext, name: string): Promise<void> {
  const r = await req.post(`${mockBase()}/__test__/faults`, {
    headers: { "X-Test-Token": composeEnv().MOCK_TEST_TOKEN! },
    data: { name, params: {} },
  });
  expect(r.status(), `set fault ${name}`).toBe(200);
}
async function faultClear(req: APIRequestContext, name: string): Promise<void> {
  const r = await req.delete(`${mockBase()}/__test__/faults/${name}`, {
    headers: { "X-Test-Token": composeEnv().MOCK_TEST_TOKEN! },
  });
  expect(r.status(), `clear fault ${name}`).toBe(204);
}

function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to the mistral base ${BASE}`).toBe(0);
}

function parseRgb(c: string): [number, number, number] {
  const m = c.match(/rgba?\(([^)]+)\)/);
  if (!m) throw new Error(`unparseable color ${c}`);
  const p = m[1]!.split(",").map((x) => parseFloat(x));
  return [p[0]!, p[1]!, p[2]!];
}
/** Warm-paper reading of a body ground: light, R >= G >= B with R > B, not pure white. */
function expectWarmPaper(c: string, label: string): void {
  const [r, g, b] = parseRgb(c);
  expect(Math.min(r, g, b), `${label} ground ${c} must be light`).toBeGreaterThanOrEqual(0xe8);
  expect(r >= g && g >= b && r > b, `${label} ground ${c} must be warm-hued (R>=G>=B, R>B)`).toBe(true);
  expect(`${r},${g},${b}`, `${label} ground must not be pure white`).not.toBe("255,255,255");
}
async function bodyBg(page: Page): Promise<string> {
  return page.evaluate(() => getComputedStyle(document.body).backgroundColor);
}
async function textContrast(page: Page, selector: string): Promise<number> {
  return page.evaluate((sel) => {
    const parse = (c: string): number[] => (c.match(/rgba?\(([^)]+)\)/)?.[1] ?? "0,0,0").split(",").map((x) => parseFloat(x));
    const lum = (p: number[]) => {
      const f = (x: number) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
      return 0.2126 * f(p[0]!) + 0.7152 * f(p[1]!) + 0.0722 * f(p[2]!);
    };
    const el = document.querySelector(sel) as HTMLElement | null;
    if (!el) return -1;
    let bg = "rgb(255, 255, 255)";
    for (let n: HTMLElement | null = el; n; n = n.parentElement) {
      const bc = getComputedStyle(n).backgroundColor;
      const a = bc.match(/rgba\([^)]+,\s*([\d.]+)\s*\)/);
      if (bc !== "rgba(0, 0, 0, 0)" && (!a || parseFloat(a[1]!) > 0.95)) { bg = bc; break; }
    }
    const a = lum(parse(getComputedStyle(el).color));
    const b = lum(parse(bg));
    return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
  }, selector);
}

const MOCK_PAGES = [
  "/app/", "/app/customers", "/app/customers/1", "/app/jobs", "/app/jobs/1", "/app/invoices", "/app/invoices/1",
];

// ───────────────────────────────────────────────────────────────────────────── TC-7.1 ──

test("[TC-7.1] restyled mock pages render the warm paper ground, still serve every frozen page, with zero stylesheet subresources", async ({ page }) => {
  const sheetRequests: string[] = [];
  page.on("request", (r) => {
    if (r.resourceType() === "stylesheet") sheetRequests.push(r.url());
  });
  await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
  expectWarmPaper(await bodyBg(page), "mock login");
  await loginMock(page);
  for (const p of MOCK_PAGES) {
    const resp = await page.goto(`${mockBase()}${p}`, { waitUntil: "load" });
    expect(resp?.status(), `${p} status`).toBe(200);
    await expect(page.locator("h1")).toBeVisible();
    expectWarmPaper(await bodyBg(page), p);
    // characterization: single inline style block, no external sheets.
    expect(await page.locator('link[rel="stylesheet"]').count(), `${p}: external stylesheet`).toBe(0);
    expect(await page.locator("style").count(), `${p}: exactly one <style> element`).toBe(1);
  }
  expect(sheetRequests, "no stylesheet subresource requests").toEqual([]);
  // characterization: the frozen worker selectors still resolve on the customers page.
  await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  expect(await page.locator("table tbody tr").count(), "customers rows render").toBeGreaterThan(0);
  expect(await page.locator("form[role=search] button[type=submit]").count()).toBeGreaterThan(0);
});

// ───────────────────────────────────────────────────────────────────────────── TC-7.4 ──

test("[TC-7.4] zero-edit governance: the mvp mock-app suite files are byte-unchanged and run as authored", async () => {
  test.setTimeout(600_000);
  // characterization: zero-diff half (TC-7.3's proof, pinned again from the e2e side).
  for (const f of [
    "tests/mock_app/test_frozen_dom_inventory.py",
    "tests/mock_app/test_mock_ui_and_faults.py",
    "tests/mock_app/test_worker_visibility_baseline.py",
    "tests/mock_app/test_s1_mock_app_smoke.py",
    "docs/design/ui-modernization/baselines/worker.json",
  ]) {
    expectZeroDiff(f);
  }
  // The files are INVOKED, never edited, against the live stack; the restyle must not break them.
  const r = execFileSync(
    "uv",
    ["run", "pytest", "tests/mock_app/test_frozen_dom_inventory.py", "tests/mock_app/test_mock_ui_and_faults.py",
      "tests/mock_app/test_worker_visibility_baseline.py", "-x", "-q", "-p", "no:cacheprovider"],
    { cwd: REPO, encoding: "utf8", env: { ...process.env }, maxBuffer: 64 * 1024 * 1024, stdio: ["ignore", "pipe", "pipe"] },
  );
  expect(r).toMatch(/passed/);
  // the new identity is what those unmodified legs ran against.
  const style = fs.readFileSync(path.join(REPO, "mock_app/src/mock_app/ui/templates/base.html"), "utf8");
  expect(style, "base.html <style> must carry the warm-paper restyle").not.toContain("--bg: #eef1f4");
});

// ───────────────────────────────────────────────────────────────────────────── TC-7.6 ──

test("[TC-7.6] fault indicators keep their text/structure and meet contrast on the warm ground", async ({ page, request }) => {
  await faultSet(request, "login_reject");
  try {
    await page.goto(`${mockBase()}/app/login`, { waitUntil: "load" });
    await page.fill("#username", "anyone");
    await page.fill("#password", "anything");
    await page.click("button[type=submit]");
    const alert = page.locator(".alert");
    // characterization: frozen text + role.
    await expect(alert).toHaveText("Invalid username or password", { timeout: 10_000 });
    await expect(alert).toHaveAttribute("role", "alert");
    expect(await textContrast(page, ".alert"), ".alert text contrast on the new ground").toBeGreaterThanOrEqual(4.5);
    expectWarmPaper(await bodyBg(page), "mock login (fault)");
  } finally {
    await faultClear(request, "login_reject");
  }
  await loginMock(page);
  await faultSet(request, "validation_error_job");
  try {
    await page.goto(`${mockBase()}/app/jobs/new`, { waitUntil: "load" });
    await page.locator("form").first().evaluate((f) => (f as HTMLFormElement).requestSubmit());
    await page.waitForLoadState("load");
    if (await page.locator(".field-error").count()) {
      expect(await textContrast(page, ".field-error"), ".field-error contrast").toBeGreaterThanOrEqual(4.5);
    }
  } finally {
    await faultClear(request, "validation_error_job");
  }
});

// ───────────────────────────────────────────────────────────────────────────── TC-7.8 ──

test("[TC-7.8] every mock page at 375px: no page-level horizontal scroll, on the warm ground", async ({ page }) => {
  await loginMock(page);
  await page.setViewportSize({ width: 375, height: 812 });
  for (const p of MOCK_PAGES) {
    await page.goto(`${mockBase()}${p}`, { waitUntil: "load" });
    const w = await page.evaluate(() => Math.max(document.documentElement.scrollWidth, document.body.scrollWidth));
    expect(w, `${p}: page-level horizontal scroll at 375px (${w}px)`).toBeLessThanOrEqual(375);
    expectWarmPaper(await bodyBg(page), `${p} @375`);
  }
  // characterization: list rows are not hidden at narrow width (worker selector stays live).
  await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  expect(await page.locator("table tbody tr").first().isVisible()).toBe(true);
});

// ───────────────────────────────────────────────────────────────────────────── TC-7.9 ──

test("[TC-7.9] side-by-side: mock (warm generic SaaS) and console (paper editorial) read as different identities", async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginMock(page);
  await page.goto(`${mockBase()}/app/`, { waitUntil: "load" });
  const mockBg = await bodyBg(page);
  expectWarmPaper(mockBg, "mock dashboard");
  const mockChrome = await page.evaluate(() => {
    const b = document.querySelector('button[type="submit"]');
    return {
      radius: b ? getComputedStyle(b).borderRadius : "no-button",
      bodyFont: getComputedStyle(document.body).fontSize,
      headerBg: getComputedStyle(document.querySelector("header")!).backgroundColor,
    };
  });
  fs.mkdirSync(path.join(REPO, "reports"), { recursive: true });
  await page.screenshot({ path: path.join(REPO, "reports/mistral-mock-dashboard-1280.png") });
  await page.goto(`${mockBase()}/app/customers`, { waitUntil: "load" });
  await page.screenshot({ path: path.join(REPO, "reports/mistral-mock-customers-1280.png") });
  const mockBtn = await page.evaluate(() => {
    const b = document.querySelector('button[type="submit"]');
    return b ? getComputedStyle(b).borderRadius : "no-button";
  });

  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const consoleBg = await bodyBg(page);
  expect(consoleBg, `mock and console grounds must differ (mock=${mockBg} console=${consoleBg})`).not.toBe(mockBg);
  await page.screenshot({ path: path.join(REPO, "reports/mistral-console-tasks-1280.png") });
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "load" });
  const consoleChrome = await page.evaluate(() => {
    const b = document.querySelector('button[type="submit"]');
    return { radius: b ? getComputedStyle(b).borderRadius : "no-button", bodyFont: getComputedStyle(document.body).fontSize };
  });
  expect(consoleChrome.radius, "console pill corner differs from the mock button corner").not.toBe(mockBtn);
  expect(mockBtn, "mock button is not the console pill").not.toBe(consoleChrome.radius);
  expect(mockChrome.bodyFont, "mock body type size differs from the console editorial 16px").not.toBe(consoleChrome.bodyFont);
  // chrome separation: mock header is a white-ish bar, distinct from the (transparent/paper) console nav tone.
  expect(parseRgb(mockChrome.headerBg).join(","), "mock header chrome differs from its own ground").not.toBe(parseRgb(mockBg).join(","));
});
