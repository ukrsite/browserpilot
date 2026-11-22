#!/usr/bin/env node
/* global process, console */
// mistral-redesign Slice 9 (TC-11.8, FR-93): the mock HTML-snapshot sidecar.
//
// capture_evidence.mjs has no HTML output (page.content() appears nowhere in it and it stays
// zero-diff), so the frozen-DOM evidence for TC-11.8 is produced here: the same walk as the main
// tool (seed + loops-paused discipline, one authenticated mock context) dumps page.content() for the
// 8 mock pages (login + the tool's 7 slugs) into <out>/mock/<slug>.html.
//
// Usage (run from the branch checkout; COMPOSE_PROJECT_NAME must be set, as for the main tool):
//   node frontend/tests/tools/capture_html.mjs --mock-url http://127.0.0.1:<mock-port> \
//     --out docs/design/mistral-redesign/<before|after> [--no-seed]

import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..", "..");
const ENV_FILE = path.join(REPO, "tests", "fixtures", "compose-test.env");
const VIEWPORT = { width: 1280, height: 800 }; // the frozen mock context size (QA TC-10.2/10.3)

// Same mock pages and ids as capture_evidence.mjs (migration-seeded literal ids, id 1).
const MOCK_PAGES = [
  { slug: "mock_login", path: () => "/app/login", auth: false },
  { slug: "mock_dashboard", path: () => "/app/" },
  { slug: "mock_customers", path: () => "/app/customers" },
  { slug: "mock_customers_detail", path: () => "/app/customers/1" },
  { slug: "mock_jobs", path: () => "/app/jobs" },
  { slug: "mock_jobs_detail", path: () => "/app/jobs/1" },
  { slug: "mock_invoices", path: () => "/app/invoices" },
  { slug: "mock_invoices_detail", path: () => "/app/invoices/1" },
];

function parseArgs(argv) {
  const out = { noSeed: false };
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    const next = () => {
      i += 1;
      if (i >= argv.length) throw new Error(`${a} needs a value`);
      return argv[i];
    };
    if (a === "--no-seed") out.noSeed = true;
    else if (a === "--mock-url") out.mockUrl = next().replace(/\/$/, "");
    else if (a === "--out") out.out = next();
    else throw new Error(`unknown flag ${a}`);
  }
  if (!out.mockUrl || !out.out) throw new Error("required flags: --mock-url --out");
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

// Loops-paused discipline (as capture_evidence.mjs): the seed's finally-block resumes the
// orchestrator/verifier loops; re-kill them so no background automation moves during the walk.
function seedAndPauseLoops(args) {
  if (args.noSeed) return;
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) {
    throw new Error("COMPOSE_PROJECT_NAME must be set so the seed targets the right stack (or pass --no-seed)");
  }
  execFileSync("uv", ["run", "python", "-m", "tests.fixtures.ui_seed", "all_states"], {
    cwd: REPO,
    env: { ...process.env, COMPOSE_PROJECT_NAME: project },
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
    stdio: "pipe",
  });
  execFileSync("docker", ["compose", "-p", project, "kill", "orchestrator", "verifier"], {
    cwd: REPO,
    encoding: "utf8",
    stdio: "pipe",
  });
}

async function mockLogin(page, base, creds) {
  await page.goto(`${base}/app/login`, { waitUntil: "load" });
  await page.fill("#username", creds.MOCK_APP_WORKER_USERNAME);
  await page.fill("#password", creds.MOCK_APP_WORKER_PASSWORD);
  await page.click("button[type=submit]");
  await page.waitForURL(/\/app(\/|$)/, { timeout: 20000 });
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const outDir = path.resolve(REPO, args.out);
  const setName = path.basename(outDir);
  if (!["before", "after"].includes(setName)) {
    throw new Error(`--out must name a before/ or after/ set directory (got ${setName})`);
  }
  const creds = composeEnv();
  seedAndPauseLoops(args);
  const htmlDir = path.join(outDir, "mock");
  mkdirSync(htmlDir, { recursive: true });

  const browser = await chromium.launch();
  const written = [];
  try {
    const ctx = await browser.newContext({ viewport: VIEWPORT });
    const page = await ctx.newPage();
    // the login page first, unauthenticated (the same order as the main tool's mock side)
    const loginPage = MOCK_PAGES.find((p) => p.auth === false);
    await page.goto(args.mockUrl + loginPage.path(), { waitUntil: "load" });
    writeFileSync(path.join(htmlDir, `${loginPage.slug}.html`), await page.content());
    written.push(loginPage.slug);
    await mockLogin(page, args.mockUrl, creds);
    for (const r of MOCK_PAGES.filter((p) => p.auth !== false)) {
      await page.goto(args.mockUrl + r.path(), { waitUntil: "load" });
      writeFileSync(path.join(htmlDir, `${r.slug}.html`), await page.content());
      written.push(r.slug);
    }
    await ctx.close();
  } finally {
    await browser.close();
  }
  console.log(`captured ${written.length} mock HTML snapshots into ${htmlDir}`);
}

main().catch((err) => {
  console.error(`capture_html: ${err && err.stack ? err.stack : err}`);
  process.exit(1);
});
