#!/usr/bin/env node
/* global process, console */
// mistral-redesign Slice 9 (TC-11.1, FR-95): the mock LOGIN capture companion.
//
// capture_evidence.mjs stays zero-diff and its route set has 7 mock slugs (login excluded), so the
// mock login page (the 8th mock cell FR-95 enumerates) is captured here, in one page, at 1280 px.
// No seed, no login submit, no loops to pause: the login page is unauthenticated and static.
//
// Usage (run from the branch checkout against either stack):
//   node frontend/tests/tools/capture_mock_login.mjs \
//     --mock-url http://127.0.0.1:<mock-port> --out docs/design/mistral-redesign/<before|after>
//
// Output: <out>/mock_login-1280.png (deterministic name; the set is the --out directory name).

import { mkdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "@playwright/test";

const HERE = path.dirname(fileURLToPath(import.meta.url));
const REPO = path.resolve(HERE, "..", "..", "..");
const VIEWPORT = { width: 1280, height: 800 }; // the frozen mock context size (QA TC-10.2/10.3)

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const a = argv[i];
    const next = () => {
      i += 1;
      if (i >= argv.length) throw new Error(`${a} needs a value`);
      return argv[i];
    };
    if (a === "--mock-url") out.mockUrl = next().replace(/\/$/, "");
    else if (a === "--out") out.out = next();
    else throw new Error(`unknown flag ${a}`);
  }
  if (!out.mockUrl || !out.out) throw new Error("required flags: --mock-url --out");
  return out;
}

async function main() {
  const args = parseArgs(process.argv.slice(2));
  const outDir = path.resolve(REPO, args.out);
  const setName = path.basename(outDir);
  if (!["before", "after"].includes(setName)) {
    throw new Error(`--out must name a before/ or after/ set directory (got ${setName})`);
  }
  mkdirSync(outDir, { recursive: true });
  const file = path.join(outDir, `mock_login-${VIEWPORT.width}.png`);

  const browser = await chromium.launch();
  try {
    const ctx = await browser.newContext({ viewport: VIEWPORT });
    const page = await ctx.newPage();
    await page.goto(`${args.mockUrl}/app/login`, { waitUntil: "load" });
    try {
      await page.waitForLoadState("networkidle", { timeout: 5000 });
    } catch {
      // static page; capture regardless
    }
    await page.screenshot({ path: file, fullPage: true });
    await ctx.close();
  } finally {
    await browser.close();
  }
  console.log(`captured mock login into ${file}`);
}

main().catch((err) => {
  console.error(`capture_mock_login: ${err && err.stack ? err.stack : err}`);
  process.exit(1);
});
