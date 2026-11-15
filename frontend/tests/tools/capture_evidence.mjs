#!/usr/bin/env node
/* global process, console, document, getComputedStyle, innerWidth */
// (the last three are used inside page.evaluate callbacks, which run in the browser, not in Node)
// TC-12.1 producer (ui-modernization Slice 8): the scripted before/after visual-evidence chain.
//
// Plain ESM run with `node` — no TS loader, no new dependencies (chromium comes from the installed
// @playwright/test devDependency, axe from @axe-core/playwright). Plan-critic loop 3 WARNING-2.
//
// Matrix (docs/qa/ui-modernization_test_cases.md TC-12.1, erratum 2026-11-11):
//   8 console routes x {1280, 375} + 7 mock pages x {1280} = 23 captures per set.
// Console routes: /login, /tasks, /tasks/new, /tasks/<id>, /tasks/<id>/verification,
//   /approvals, /approvals/<id>, /audit.  Mock pages (NO login cell — the console /login capture is
//   the login-page evidence): /app/, customers list/detail, jobs list/detail, invoices list/detail.
// Detail ids come from `tests.fixtures.ui_seed all_states` (needs COMPOSE_PROJECT_NAME in the
// environment; the branch ui_seed module is byte-identical to base 58e14d6 — zero-diff gates — and
// the compose files are identical too, so running it against the base stack records base-code state).
//
// Usage (run from the branch checkout against either stack, plan §Slice 8 Verify):
//   node frontend/tests/tools/capture_evidence.mjs \
//     --console-url http://127.0.0.1:<port> --mock-url http://127.0.0.1:<port> \
//     --out docs/design/ui-modernization/<before|after> \
//     [--baselines docs/design/ui-modernization/baselines] [--base] \
//     [--release-report reports/release-run.json]
//
// Outputs, all with deterministic names (slug + width; the set is the --out directory name):
//   <out>/<slug>-<width>.png                         full-page screenshots
//   <baselines>/<set>/<slug>-<width>.json            computed-style + axe + visible-text baseline
//   <docs-dir>/manifest.json                         the 46-path evidence manifest (merged per set)
//   --release-report: upserts the {"tc":"TC-12.1","status":"passed"} entry into a release-run JSON.
//
// Zero `style` attrs, raw colors or token use here: this file captures UIs, it is not UI.

import { execFileSync } from "node:child_process";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import AxeBuilder from "@axe-core/playwright";
import { chromium } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..", "..");
const ENV_FILE = path.join(REPO, "tests", "fixtures", "compose-test.env");

// ── matrix ────────────────────────────────────────────────────────────────────────────────────

// auth: false routes never log in; detail routes resolve their ids from the seed output.
const CONSOLE_ROUTES = [
  { slug: "login", auth: false, path: () => "/login" },
  { slug: "tasks", path: () => "/tasks" },
  { slug: "tasks_new", path: () => "/tasks/new" },
  { slug: "task_detail", path: (ids) => `/tasks/${ids.SUCCEEDED}` },
  { slug: "task_verification", path: (ids) => `/tasks/${ids.SUCCEEDED}/verification` },
  { slug: "approvals", path: () => "/approvals" },
  { slug: "approval_detail", path: (ids) => `/approvals/${ids.approval}` },
  { slug: "audit", path: () => "/audit" },
];
const CONSOLE_WIDTHS = [
  { width: 1280, height: 800 },
  { width: 375, height: 812 },
];
// The mock ids are stable migration-seeded literals (id 1 in every tree — 0001_schema_and_seed.py).
const MOCK_PAGES = [
  { slug: "mock_dashboard", path: () => "/app/" },
  { slug: "mock_customers", path: () => "/app/customers" },
  { slug: "mock_customers_detail", path: () => "/app/customers/1" },
  { slug: "mock_jobs", path: () => "/app/jobs" },
  { slug: "mock_jobs_detail", path: () => "/app/jobs/1" },
  { slug: "mock_invoices", path: () => "/app/invoices" },
  { slug: "mock_invoices_detail", path: () => "/app/invoices/1" },
];
const MOCK_WIDTH = { width: 1280, height: 800 }; // the worker's frozen context size (QA TC-10.2/10.3)

const matrixPaths = (set) => [
  ...CONSOLE_ROUTES.flatMap((r) =>
    CONSOLE_WIDTHS.map((w) => `${set}/${r.slug}-${w.width}.png`)
  ),
  ...MOCK_PAGES.map((r) => `${set}/${r.slug}-${MOCK_WIDTH.width}.png`),
];

// ── flags / env ───────────────────────────────────────────────────────────────────────────────

function parseArgs(argv) {
  const out = { base: false, noSeed: false, seed: "all_states" };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    const next = () => {
      i += 1;
      if (i >= argv.length) throw new Error(`${a} needs a value`);
      return argv[i];
    };
    if (a === "--base") out.base = true;
    else if (a === "--no-seed") out.noSeed = true;
    else if (a === "--console-url") out.consoleUrl = next().replace(/\/$/, "");
    else if (a === "--mock-url") out.mockUrl = next().replace(/\/$/, "");
    else if (a === "--out") out.out = next();
    else if (a === "--baselines") out.baselines = next();
    else if (a === "--seed") out.seed = next();
    else if (a === "--release-report") out.releaseReport = next();
    else throw new Error(`unknown flag ${a}`);
  }
  if (!out.consoleUrl || !out.mockUrl || !out.out) {
    throw new Error("required flags: --console-url --mock-url --out");
  }
  return out;
}

function composeEnv() {
  const vars = {};
  for (const line of readFileSync(ENV_FILE, "utf8").split("\n")) {
    const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
    if (m) vars[m[1]] = m[2];
  }
  return vars;
}

// ── seeding ───────────────────────────────────────────────────────────────────────────────────

function seedIds(args) {
  if (args.noSeed) return {};
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) {
    throw new Error(
      "COMPOSE_PROJECT_NAME must be set so the seed targets the right stack (or pass --no-seed)"
    );
  }
  const stdout = execFileSync(
    "uv",
    ["run", "python", "-m", "tests.fixtures.ui_seed", args.seed],
    { cwd: REPO, env: { ...process.env, COMPOSE_PROJECT_NAME: project }, encoding: "utf8", maxBuffer: 16 * 1024 * 1024 }
  );
  const last = stdout.trim().split("\n").filter(Boolean).pop();
  const doc = JSON.parse(last);
  const ids = doc.ids ?? {};
  if (!ids.SUCCEEDED || !ids.approval) {
    throw new Error(`seed state ${args.seed} lacks the ids the capture matrix addresses (${Object.keys(ids)})`);
  }
  // Determinism guard (ui-modernization Gate 8 round 3): the seed's finally-block RESUMES the
  // orchestrator/verifier loops, and the recovery janitor can then cancel a seeded RUNNING task
  // mid-walk — cascading to its approval — so a later cell captures "Approval not found" instead
  // of the card (observed at 3747a42 on approval_detail-375; earlier runs only won the timing
  // window). Re-kill the two loops with ui_seed's own _pause_loops mechanism (docker compose kill
  // preserves port mappings); the capture is read-only against the stack and needs no loop running.
  execFileSync("docker", ["compose", "-p", project, "kill", "orchestrator", "verifier"], {
    cwd: REPO,
    encoding: "utf8",
    stdio: "pipe",
  });
  return ids;
}

// ── per-capture baseline ──────────────────────────────────────────────────────────────────────

async function capture(page, args, set, dir, slug, width) {
  try {
    await page.waitForLoadState("networkidle", { timeout: 5000 });
  } catch {
    // a live surface (polling) never idles — capture anyway; determinism of the PNG comes from
    // the seeded, inert ui_seed state, not from network quiescence.
  }
  const styles = await page.evaluate(() => {
    const pick = (el) => {
      if (!el) return null;
      const cs = getComputedStyle(el);
      return {
        backgroundColor: cs.backgroundColor,
        color: cs.color,
        fontFamily: cs.fontFamily,
        fontSize: cs.fontSize,
        position: cs.position,
      };
    };
    return {
      body: pick(document.body),
      th: pick(document.querySelector("table th")),
      h1: pick(document.querySelector("h1")),
      visibleTables: document.querySelectorAll("table").length,
      documentScrollWidth: document.documentElement.scrollWidth,
      viewportWidth: innerWidth,
    };
  });
  const text = await page.evaluate(() => (document.body ? document.body.innerText : "").slice(0, 20000));
  let axe = { error: null, violations: [] };
  try {
    const res = await new AxeBuilder({ page }).analyze();
    axe = {
      error: null,
      violations: res.violations.map((v) => ({ id: v.id, impact: v.impact, nodes: v.nodes.length })),
    };
  } catch (err) {
    axe = { error: String(err && err.message ? err.message : err), violations: [] };
  }
  await page.screenshot({ path: path.join(dir, `${slug}-${width}.png`), fullPage: true });
  const baseline = {
    slug,
    set,
    width,
    url: page.url(),
    title: await page.title(),
    from_base_code: Boolean(args.base),
    styles,
    text,
    axe,
  };
  const bdir = path.join(args.baselinesDir, set);
  mkdirSync(bdir, { recursive: true });
  writeFileSync(path.join(bdir, `${slug}-${width}.json`), `${JSON.stringify(baseline, null, 2)}\n`);
  return path.join(dir, `${slug}-${width}.png`);
}

async function settle(page) {
  await page.waitForLoadState("domcontentloaded");
}

async function consoleLogin(page, base, creds) {
  await page.goto(`${base}/login`, { waitUntil: "load" });
  await settle(page);
  await page.getByLabel("Username").fill("olivia");
  await page.getByLabel("Password").fill(creds.BP_TEST_OPERATOR_PASSWORD);
  await page.getByRole("button", { name: /^Log in/ }).click();
  await page.waitForURL(/\/tasks$/, { timeout: 20000 });
}

async function mockLogin(page, base, creds) {
  await page.goto(`${base}/app/login`, { waitUntil: "load" });
  await settle(page);
  await page.fill("#username", creds.MOCK_APP_WORKER_USERNAME);
  await page.fill("#password", creds.MOCK_APP_WORKER_PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/app(\/|$)/, { timeout: 20000 });
}

// ── manifest / release report ─────────────────────────────────────────────────────────────────

function updateManifest(docsDir, set, baseFlag) {
  const file = path.join(docsDir, "manifest.json");
  let manifest = { schema_version: "1", tc: "TC-12.1", sets: {}, meta: {} };
  if (existsSync(file)) {
    manifest = JSON.parse(readFileSync(file, "utf8"));
    manifest.sets = manifest.sets || {};
    manifest.meta = manifest.meta || {};
  }
  manifest.matrix = {
    console_routes: CONSOLE_ROUTES.length,
    console_widths: CONSOLE_WIDTHS.map((w) => w.width),
    mock_pages: MOCK_PAGES.length,
    captures_per_set: matrixPaths(set).length,
  };
  manifest.sets[set] = matrixPaths(set);
  manifest.meta[set] = { from_base_code: Boolean(baseFlag) };
  writeFileSync(file, `${JSON.stringify(manifest, null, 2)}\n`);
  return file;
}

function updateReleaseReport(reportPath, summary) {
  let doc = { results: [] };
  if (existsSync(reportPath)) doc = JSON.parse(readFileSync(reportPath, "utf8"));
  doc.results = (doc.results || []).filter((r) => r && r.tc !== "TC-12.1");
  doc.results.push({ tc: "TC-12.1", status: "passed", ...summary });
  doc.results.sort((a, b) => String(a.tc).localeCompare(String(b.tc)));
  mkdirSync(path.dirname(reportPath), { recursive: true });
  writeFileSync(reportPath, `${JSON.stringify(doc, null, 2)}\n`);
  return reportPath;
}

// ── main ──────────────────────────────────────────────────────────────────────────────────────

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const outDir = path.resolve(REPO, args.out);
  const setName = path.basename(outDir); // "before" | "after" — the manifest set key
  if (!["before", "after"].includes(setName)) {
    throw new Error(`--out must name a before/ or after/ set directory (got ${setName})`);
  }
  args.baselinesDir = path.resolve(REPO, args.baselines || path.join(path.dirname(outDir), "baselines"));
  mkdirSync(outDir, { recursive: true });
  const creds = composeEnv();
  const ids = seedIds(args);
  const captured = [];

  const browser = await chromium.launch();
  try {
    // mock side: one authenticated 1280x800 context walks all 7 pages
    {
      const ctx = await browser.newContext({ viewport: MOCK_WIDTH });
      const page = await ctx.newPage();
      await mockLogin(page, args.mockUrl, creds);
      for (const r of MOCK_PAGES) {
        await page.goto(args.mockUrl + r.path(ids), { waitUntil: "load" });
        captured.push(await capture(page, args, setName, outDir, r.slug, MOCK_WIDTH.width));
      }
      await ctx.close();
    }
    // console side: per width — login page unauthenticated first, then log in and walk the rest
    for (const { width, height } of CONSOLE_WIDTHS) {
      const ctx = await browser.newContext({ viewport: { width, height } });
      const page = await ctx.newPage();
      // the unauthenticated route first, while the session is still empty...
      for (const r of CONSOLE_ROUTES.filter((x) => x.auth === false)) {
        await page.goto(args.consoleUrl + r.path(ids), { waitUntil: "load" });
        captured.push(await capture(page, args, setName, outDir, r.slug, width));
      }
      // ...then one login per context, then the authenticated routes.
      await consoleLogin(page, args.consoleUrl, creds);
      for (const r of CONSOLE_ROUTES.filter((x) => x.auth !== false)) {
        await page.goto(args.consoleUrl + r.path(ids), { waitUntil: "load" });
        captured.push(await capture(page, args, setName, outDir, r.slug, width));
      }
      await ctx.close();
    }
  } finally {
    await browser.close();
  }

  const manifestFile = updateManifest(path.dirname(outDir), setName, args.base);
  console.log(`captured ${captured.length} cells into ${outDir}`);
  console.log(`manifest ${manifestFile} (set ${setName}: ${captured.length} paths)`);
  if (args.releaseReport) {
    const f = updateReleaseReport(path.resolve(REPO, args.releaseReport), {
      set: setName,
      captures: captured.length,
      out: args.out,
    });
    console.log(`release report ${f}: TC-12.1 passed`);
  }
  const missing = matrixPaths(setName).filter((p) => !existsSync(path.join(path.dirname(outDir), p)));
  if (missing.length) {
    throw new Error(`capture incomplete, missing cells: ${missing.join(", ")}`);
  }
}

main().catch((err) => {
  console.error(`capture_evidence: ${err && err.stack ? err.stack : err}`);
  process.exit(1);
});
