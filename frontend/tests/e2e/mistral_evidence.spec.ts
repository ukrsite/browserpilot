// mistral-redesign Slice 9 — the visual-evidence chain (QA TC-11.1, 11.3, 11.5, 11.7, 11.8; FR-95,
// FR-93, FR-89, AC-45/46). The spec is the CONSUMED playwright input for S9 (pw-s9.json): only the
// cases below count toward coverage; every other pre-existing spec is an unconsumed regression leg.
//
// Two modes:
//  - default (verify runs): asserts the committed evidence set and the live motion invariants;
//  - BP_EVIDENCE_WRITE=1 (capture run only): additionally writes the motion artifacts under
//    docs/design/mistral-redesign/motion/ with the loops paused first (the capture discipline).
//    The PNG/HTML console and mock captures themselves come from the scripted tools, never from here.
//
// [TC-11.5] spawns the full MVP pytest suite (minus the T3-only release tier) plus `make lint` against
// the live services and asserts exit 0 for each. The spawn is path-invoked only; it costs nothing
// outside S9's Verify because playwright's default run never selects a file it is not pointed at.
import { test, expect, type Page } from "@playwright/test";
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, runSeed, REPO } from "./helpers/login";

const DOCS = path.join(REPO, "docs", "design", "mistral-redesign");
const MOTION = path.join(DOCS, "motion");
const WRITE = process.env.BP_EVIDENCE_WRITE === "1";
const PAPER = "rgb(251, 249, 245)"; // oklch(0.982 0.005 85) as composited by the browser

// ── probes ────────────────────────────────────────────────────────────────────────────────────

interface VtWin {
  __vtCalls: number;
  __vtOpen: number;
  __vtMaxAnim: number;
  __vtMaxOpen: number;
}

/** Counts startViewTransition calls and samples concurrent ::view-transition-* animations. It
 *  never replaces the behaviour: the real API still runs; the counter only observes it. */
function vtCountInit(): void {
  const w = window as unknown as VtWin;
  w.__vtCalls = 0;
  w.__vtOpen = 0;
  w.__vtMaxAnim = 0;
  w.__vtMaxOpen = 0;
  const proto = Document.prototype as unknown as {
    startViewTransition?: (...a: unknown[]) => { finished: Promise<void> };
  };
  const orig = proto.startViewTransition;
  if (typeof orig === "function") {
    proto.startViewTransition = function (this: Document, ...args: unknown[]) {
      w.__vtCalls++;
      w.__vtOpen++;
      w.__vtMaxOpen = Math.max(w.__vtMaxOpen, w.__vtOpen);
      const t = orig.apply(this, args);
      t.finished
        .then(
          () => undefined,
          () => undefined,
        )
        .then(() => {
          w.__vtOpen--;
        });
      return t;
    };
  }
  const sample = (): void => {
    let n = 0;
    for (const a of document.getAnimations()) {
      const eff = a.effect as KeyframeEffect | null;
      const pe = eff?.pseudoElement;
      // a fade frame = a running old/new root snapshot animation (the same definition as TC-3.3/3.5)
      const isFade = pe === "::view-transition-old(root)" || pe === "::view-transition-new(root)";
      if (isFade && Number(eff?.getComputedTiming().duration) > 0.01) n++;
    }
    w.__vtMaxAnim = Math.max(w.__vtMaxAnim, n);
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
}

/** A5 degrade: the unsupported-API browser. Deleting the method before load is the TC-3.6 setup. */
function vtDeletedInit(): void {
  const proto = Document.prototype as unknown as { startViewTransition?: unknown };
  delete proto.startViewTransition;
  Object.defineProperty(document, "startViewTransition", { value: undefined, configurable: true });
}

async function probe(page: Page): Promise<{ calls: number; maxAnim: number; maxOpen: number }> {
  return page.evaluate(() => {
    const w = window as unknown as VtWin;
    return { calls: w.__vtCalls, maxAnim: w.__vtMaxAnim, maxOpen: w.__vtMaxOpen };
  });
}

async function settle(page: Page): Promise<void> {
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(null)))));
  await page.waitForTimeout(400);
}

/** Pause the background loops for a capture walk (the ui_seed/_pause_loops discipline that
 *  capture_evidence.mjs uses: docker compose kill preserves port mappings). Write mode only. */
function pauseLoops(): void {
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) throw new Error("COMPOSE_PROJECT_NAME must be set for the capture walk");
  execFileSync("docker", ["compose", "-p", project, "kill", "orchestrator", "verifier"], {
    cwd: REPO,
    stdio: "pipe",
    encoding: "utf8",
  });
}

function readJson<T>(file: string): T {
  expect(fs.existsSync(file), `missing motion artifact ${path.relative(REPO, file)} — run the S9 capture walk`).toBe(true);
  return JSON.parse(fs.readFileSync(file, "utf8")) as T;
}

test.beforeEach(() => {
  runSeed(["cancel-live"]); // users + free profile slots (same hygiene as the other mistral specs)
  if (WRITE) pauseLoops(); // every capture walk runs with the background loops paused, start to finish
});

// ── TC-11.1 — every manifest PNG exists (the release-tier counterpart is deferred to make release-run)

test("[TC-11.1] every PNG the committed manifest lists exists at its deterministic name", () => {
  const manifest = JSON.parse(fs.readFileSync(path.join(DOCS, "manifest.json"), "utf8")) as {
    sets: Record<string, string[]>;
  };
  const missing = Object.entries(manifest.sets).flatMap(([set, paths]) =>
    paths.filter((p) => !fs.existsSync(path.join(DOCS, p))).map((p) => `${set}: ${p}`),
  );
  expect(missing, `missing captures:\n${missing.join("\n")}`).toEqual([]);
});

// ── TC-11.3 — motion evidence: fade frames, reduced motion, instant step, A5 degrade ─────────────

test("[TC-11.3] (a) a console->console route fade is captured as frames with exactly one transition", async ({ page }) => {
  await page.addInitScript(vtCountInit);
  await loginOperator(page);
  await settle(page);
  const dir = path.join(MOTION, "fade-frames");
  if (WRITE) fs.mkdirSync(dir, { recursive: true });
  const cdp = await page.context().newCDPSession(page);
  await cdp.send("Animation.enable");
  // Slow the view-transition clock so frames can be taken between its start and end.
  if (WRITE) await cdp.send("Animation.setPlaybackRate", { playbackRate: 0.1 });
  const before = await probe(page);
  await page.getByRole("link", { name: "Approvals" }).click();
  await page.waitForURL(/\/approvals$/);
  let frames = 0;
  for (let i = 0; i < 8 && WRITE; i++) {
    await page.screenshot({ path: path.join(dir, `frame-${String(i).padStart(2, "0")}.png`) });
    frames++;
    await page.waitForTimeout(60);
  }
  await cdp.send("Animation.setPlaybackRate", { playbackRate: 1 });
  await settle(page);
  const after = await probe(page);
  expect(after.calls - before.calls, "exactly one startViewTransition per console navigation").toBe(1);
  expect(after.maxOpen, "never two transitions open at once").toBeLessThanOrEqual(1);
  expect(after.maxAnim, "the fade animates ::view-transition-* while it runs").toBeGreaterThanOrEqual(1);
  if (WRITE) {
    fs.writeFileSync(
      path.join(MOTION, "fade-frames.json"),
      `${JSON.stringify({ route: "/tasks -> /approvals", playbackRate: 0.1, frames, transitions: after.calls - before.calls, maxConcurrentTransitions: after.maxOpen }, null, 2)}\n`,
    );
  }
});

test("[TC-11.3] (b) reduced motion: zero fade animation frames; the captured set shows no transition", async ({ page }) => {
  await page.addInitScript(vtCountInit);
  await page.emulateMedia({ reducedMotion: "reduce" });
  await loginOperator(page);
  await settle(page);
  const before = await probe(page);
  await page.getByRole("link", { name: "Approvals" }).click();
  await page.waitForURL(/\/approvals$/);
  await settle(page);
  const after = await probe(page);
  expect(after.maxAnim, "zero ::view-transition-* animation frames under reduced motion").toBe(0);
  if (WRITE) {
    fs.mkdirSync(MOTION, { recursive: true });
    await page.screenshot({ path: path.join(MOTION, "reduced-motion-approvals-1280.png") });
    fs.writeFileSync(
      path.join(MOTION, "reduced-motion.json"),
      `${JSON.stringify({ emulated: "prefers-reduced-motion: reduce", transitionCalls: after.calls - before.calls, animationFrames: after.maxAnim }, null, 2)}\n`,
    );
  }
});

test("[TC-11.3] (c) live step update on the task list: instant, no animation on data arrival", async ({ page }) => {
  await page.addInitScript(vtCountInit);
  await loginOperator(page);
  await page.goto(`${process.env.BP_UI_URL}/tasks`, { waitUntil: "load" });
  await settle(page);
  const before = await probe(page);
  let maxRunning = 0;
  for (let i = 0; i < 6; i++) {
    // one poll window (the list polls on its own cadence); sample running CSS animations
    maxRunning = Math.max(
      maxRunning,
      await page.evaluate(() => document.getAnimations().filter((a) => a.playState === "running").length),
    );
    await page.waitForTimeout(500);
  }
  const after = await probe(page);
  expect(after.calls - before.calls, "no view transition on data arrival").toBe(0);
  if (WRITE) {
    fs.mkdirSync(MOTION, { recursive: true });
    await page.screenshot({ path: path.join(MOTION, "instant-step-tasks-1280.png") });
    fs.writeFileSync(
      path.join(MOTION, "instant-step.json"),
      `${JSON.stringify({ surface: "/tasks", pollWindowMs: 3000, transitionCalls: after.calls - before.calls, maxRunningAnimations: maxRunning }, null, 2)}\n`,
    );
  }
});

test("[TC-11.3] (d) A5 unsupported-API capture: navigation is instant with zero page errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await page.addInitScript(vtDeletedInit);
  await loginOperator(page);
  await settle(page);
  await page.getByRole("link", { name: "Approvals" }).click();
  await page.waitForURL(/\/approvals$/);
  await settle(page);
  const layout = await page.evaluate(() => ({ scroll: document.documentElement.scrollWidth, width: innerWidth }));
  expect(errors, "no uncaught page errors on the degraded path").toEqual([]);
  expect(layout.scroll, "no horizontal overflow on the degraded path").toBeLessThanOrEqual(layout.width);
  if (WRITE) {
    fs.mkdirSync(MOTION, { recursive: true });
    await page.screenshot({ path: path.join(MOTION, "a5-degrade-approvals-1280.png") });
    fs.writeFileSync(
      path.join(MOTION, "a5-degrade.json"),
      `${JSON.stringify({ api: "document.startViewTransition deleted before load", pageErrors: errors.length, horizontalOverflow: layout.scroll > layout.width }, null, 2)}\n`,
    );
  }
});

// ── TC-11.7 — the A5 capture is in the set and matches TC-3.6's runtime behaviour ───────────────

test("[TC-11.7] the A5 degrade capture exists and records an instant, error-free navigation", () => {
  const png = path.join(MOTION, "a5-degrade-approvals-1280.png");
  expect(fs.existsSync(png), "A5 capture PNG present").toBe(true);
  const a5 = readJson<{ pageErrors: number; horizontalOverflow: boolean }>(path.join(MOTION, "a5-degrade.json"));
  expect(a5.pageErrors).toBe(0);
  expect(a5.horizontalOverflow).toBe(false);
});

// ── TC-11.8 — mock HTML parity: style-stripped byte identity, with a negative control ────────────

const MOCK_SLUGS = [
  "mock_login",
  "mock_dashboard",
  "mock_customers",
  "mock_customers_detail",
  "mock_jobs",
  "mock_jobs_detail",
  "mock_invoices",
  "mock_invoices_detail",
];

// The per-request CSRF nonce on the login form is the one non-style value that differs between two
// captures of the same page (it is minted per GET); it is normalised, never ignored: the nonce's
// presence and shape stay asserted by the comparison.
function stripStyles(html: string): string {
  return html
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/gi, "")
    .replace(/(name="csrf_token" value=")[0-9a-f]{64}(")/g, "$1<csrf>$2");
}

test("[TC-11.8] each mock page's before/after HTML is identical once <style> is stripped (negative control live)", () => {
  const diffs: string[] = [];
  for (const slug of MOCK_SLUGS) {
    const b = path.join(DOCS, "before", "mock", `${slug}.html`);
    const a = path.join(DOCS, "after", "mock", `${slug}.html`);
    expect(fs.existsSync(b) && fs.existsSync(a), `${slug}: before and after HTML both committed`).toBe(true);
    const bs = stripStyles(fs.readFileSync(b, "utf8"));
    const as = stripStyles(fs.readFileSync(a, "utf8"));
    if (bs !== as) diffs.push(slug);
  }
  expect(diffs, `frozen DOM differs (beyond <style>) on: ${diffs.join(", ")}`).toEqual([]);
  // negative control: the comparison must notice a seeded non-style change
  const sample = stripStyles(fs.readFileSync(path.join(DOCS, "before", "mock", "mock_dashboard.html"), "utf8"));
  expect(stripStyles(sample + "<p>seeded</p>"), "control: a DOM edit is detected").not.toEqual(sample);
});

// ── TC-11.5 — full behavioural regression run (path-invoked; long) ─────────────────────────────

test("[TC-11.5] the MVP pytest suite (minus the T3 release tier) and make lint exit 0 on this branch", async () => {
  test.setTimeout(4 * 60 * 60 * 1000);
  const envFile = path.join(REPO, "tests", "fixtures", "compose-test.env");
  const env: NodeJS.ProcessEnv = { ...process.env };
  for (const line of fs.readFileSync(envFile, "utf8").split("\n")) {
    const m = line.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/);
    if (m && env[m[1]!] === undefined) env[m[1]!] = m[2];
  }
  const pytest = spawnSync("uv", ["run", "pytest", "tests", "--ignore=tests/nfr/release", "-q"], {
    cwd: REPO,
    env,
    encoding: "utf8",
    maxBuffer: 256 * 1024 * 1024,
  });
  const lint = spawnSync("make", ["lint"], { cwd: REPO, env, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  const tail = (s: string | null) => (s ?? "").split("\n").slice(-25).join("\n");
  expect(pytest.status, `pytest exit (tail):\n${tail(pytest.stdout)}\n${tail(pytest.stderr)}`).toBe(0);
  expect(lint.status, `make lint exit (tail):\n${tail(lint.stdout)}\n${tail(lint.stderr)}`).toBe(0);
});
