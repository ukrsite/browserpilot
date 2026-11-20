import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, seed, runSeed, UI_URL, REPO } from "./helpers/login";

// Slice 5 — task detail step trail (ui-modernization). Cases: docs/qa/ui-modernization_test_cases.md
// §3.3 (TC-3.1…TC-3.8) under plan §0.5 tag discipline: discrete [TC-x.y] titles; TC-3.2/3.4/3.6/3.8
// are suite-reference cases — they re-assert the same user-visible outcome the named mvp legs cover
// against the modernized surface AND assert zero-diff on those pre-existing files (NFR-24/AC-32).
// Class-level DOM assertions only: every id/role/name/text contract the base commit produced stays
// byte-identical (FR-78); the 404 and 409 render paths keep their specific treatments and are never
// asserted through the FR-75 generic error fingerprint.

/** Delay the first GET matching urlGlob (route intercept, per modernization_tracer.spec.ts's
 *  pattern); later requests fall through untouched — the "first fetch pending" window the
 *  skeleton cases observe. */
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

/** Strict-monochrome audit (TC-3.4 / design.md): every CHROMATIC computed color used by a visible
 *  element inside <main> must be one of the declared state/accent tokens — neutral families stay
 *  near-colorless. Returns the offending colors plus whether state-err appears (the error/diff
 *  presentation carrying the meaning). */
async function chromaticAudit(page: import("@playwright/test").Page): Promise<{ offenders: string[]; errUsed: boolean }> {
  return page.evaluate(() => {
    // Browser-probe serialization: resolve a token by painting it onto a throwaway span and
    // reading the computed rgb — exact browser-vs-browser equality with zero node-side color
    // math, and independent of the declaration SYNTAX (hex today, oklch after mistral S1).
    // (declared characterization: green in both identity worlds by construction)
    const probe = (cssColor: string): string => {
      const s = document.createElement("span");
      s.style.color = cssColor;
      s.textContent = "probe";
      document.body.appendChild(s);
      const rgb = getComputedStyle(s).color;
      s.remove();
      return rgb;
    };
    const allow = new Set(
      ["--accent", "--on-accent"]
        .concat(["ok", "warn", "err", "info", "neutral", "violet", "proposed"].flatMap((s) => [`--state-${s}`, `--state-${s}-on`, `--state-${s}-tint`]))
        .map((v) => probe(`var(${v})`)),
    );
    // channels 0-255 for rgb()/rgba(), and for oklch() (Chromium keeps the token form in computed
    // style, so the oklch is converted here — OKLab -> linear sRGB -> sRGB — before the chroma test)
    const toRgb = (v: string): number[] | null => {
      const m = v.match(/rgba?\((\d+), (\d+), (\d+)/);
      if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
      const o = v.match(/^oklch\(\s*([\d.]+)(%?)\s+([\d.]+)\s+([\d.]+)/);
      if (!o) return null;
      const L = parseFloat(o[1]) / (o[2] ? 100 : 1), C = parseFloat(o[3]), H = (parseFloat(o[4]) * Math.PI) / 180;
      const a = C * Math.cos(H), b = C * Math.sin(H);
      const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
      const mm = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
      const s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
      const enc = (x: number): number => {
        const y = Math.min(1, Math.max(0, x));
        return 255 * (y <= 0.0031308 ? 12.92 * y : 1.055 * Math.pow(y, 1 / 2.4) - 0.055);
      };
      return [
        enc(4.0767416621 * l - 3.3077115913 * mm + 0.2309699292 * s),
        enc(-1.2684380046 * l + 2.6097574011 * mm - 0.3413193965 * s),
        enc(-0.0041960863 * l - 0.7034186147 * mm + 1.7076147010 * s),
      ];
    };
    const chroma = (m: number[] | null): number | null => {
      if (!m) return null;
      return Math.max(m[0], m[1], m[2]) - Math.min(m[0], m[1], m[2]);
    };
    const offenders: string[] = [];
    let errUsed = false;
    // the error presentation is the err family: the token, its -on ink (text) and its -tint wash
    const errFam = new Set([probe("var(--state-err)"), probe("var(--state-err-on)"), probe("var(--state-err-tint)")]);
    for (const el of Array.from(document.querySelectorAll("main, main *"))) {
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      for (const prop of ["color", "backgroundColor", "borderLeftColor"] as const) {
        if (prop === "borderLeftColor" && parseFloat(cs.borderLeftWidth) === 0) continue;
        const value = cs[prop];
        if (prop === "backgroundColor" && (value === "rgba(0, 0, 0, 0)" || value === "transparent")) continue;
        const c = chroma(toRgb(value));
        if (c !== null && c > 24) {
          if (!allow.has(value)) offenders.push(`${el.tagName.toLowerCase()}.${el.className} ${prop}=${value}`);
          if (errFam.has(value)) errUsed = true;
        }
      }
    }
    return { offenders, errUsed };
  });
}

// No beforeEach hygiene needed: every named seed state runs the fixture's _reset() first
// (tests/fixtures/ui_seed.py), so profile slots are always free at each test's start.

test("[TC-3.1] a delayed first detail fetch shows the aria-busy trail skeleton, content swaps in instantly with no arrival animation", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  // park first so the /tasks landing poll cannot consume the delayed "first GET" (tracer pattern)
  await page.goto("about:blank");
  await delayFirstGet(page, `**/api/tasks/${ids.running}*`, 3000);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });

  const skeleton = page.locator(".skeleton");
  await expect(skeleton.first()).toBeVisible();
  await expect(skeleton.first()).toHaveAttribute("aria-busy", "true");
  // no final content while pending: instruction text, steps heading, queue facts all absent
  await expect(page.getByText("Create an invoice for Beta Heating Ltd with the annual service amount.")).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Steps", exact: true })).toHaveCount(0);
  await expect(page.locator('[data-testid="step-list"]')).toHaveCount(0);
  // token-only skeleton — CSP forbids inline styles; the page must stay style-attribute-free
  await expect(page.locator("main [style]")).toHaveCount(0);

  // Response arrives: instant swap, zero skeleton residue.
  await expect(page.getByText("Create an invoice for Beta Heating Ltd with the annual service amount.")).toBeVisible();
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
  // FR-73/NFR-20: nothing animates on arrival — no transition on the trail container.
  const durations = await page.evaluate(() => {
    const wrapper = document.querySelector('[data-testid="step-list"]')?.parentElement;
    const trail = document.querySelector('[data-testid="step-list"]');
    const first = document.querySelector('[data-testid="step-list"] > li');
    return [wrapper, trail, first]
      .filter((el): el is Element => el !== null)
      .map((el) => getComputedStyle(el).transitionDuration);
  });
  expect(durations.length).toBeGreaterThan(0);
  for (const d of durations) expect(d).toBe("0s");
  // the trail keeps the design.md signature: 3px left rail in a state color
  await expect(page.locator('[data-testid="step-list"] > li').first()).toHaveCSS("border-left-width", "3px");
});

test("[TC-3.2] mvp cursor-fetch facts hold on the modernized trail: steps 1..40 in order, lost/duplicate-free; referenced specs zero-diff", async ({ page }) => {
  // Suite-reference case (plan §0.5-2) for mvp TC-19.2 (cursor fetch, tests/integration/core/
  // test_intake_ambiguity_ids.py) and TC-19.11 (task_list.spec.ts): the user-visible outcome the
  // cursor contract guarantees — every step appears exactly once in seq order, none lost or
  // duplicated across the incremental after_seq fetches — re-asserted against the restyled trail.
  const ids = seed("steps40") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="step-list"] > li')).toHaveCount(40);
  const seqs = await page.locator('[data-testid="step-list"] > li .seq').allTextContents();
  expect(seqs.map((s) => s.trim())).toEqual(Array.from({ length: 40 }, (_, i) => `#${i + 1}`));
  expect(new Set(seqs).size).toBe(40); // duplicate-free
  expectZeroDiff([
    "frontend/tests/e2e/task_live.spec.ts",
    "frontend/tests/e2e/task_list.spec.ts",
    "tests/integration/core/test_intake_ambiguity_ids.py",
  ]);
});

test("[TC-3.3] the StepTimeline DOM contract survives: action chips, validation verdicts, approval status, execution facts and header items unchanged", async ({ page }) => {
  const ids = seed("steps40") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  // action chip per step (typed action_registry name in mono chip styling), validation verdict text
  for (const type of ["navigate", "read_snapshot", "fill", "click", "unparseable"]) {
    await expect(page.locator('[data-testid="step-list"] code.chip.mono').filter({ hasText: type }).first()).toBeVisible();
  }
  await expect(page.locator('[data-testid="step-list"] > li.invalid')).toHaveCount(5);
  await expect(page.locator('[data-testid="step-list"] > li.invalid').first()).toContainText("Validation failed");
  await expect(page.locator('[data-testid="step-list"] > li').filter({ hasText: "succeeded" }).first()).toBeVisible();
  // sanitized snapshot reference stays visible per snapshotted step
  await expect(page.locator('[data-testid="step-list"] > li').filter({ hasText: "snapshot" }).first()).toBeVisible();
  // approval status selector + resolved target (FR-41 fields) — via a task that has them
  const pend = seed("pending_approval") as unknown as { task: string };
  await page.goto(`${UI_URL}/tasks/${pend.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="step-list"] a[href*="/approvals/"]').first()).toBeVisible();
  const fr48 = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await page.goto(`${UI_URL}/tasks/${fr48.tasks.WORKER_INTERRUPTED}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="step-list"] > li').filter({ hasText: "target" }).first()).toContainText("Create invoice");
  // TC-19.1 header items with unchanged content: queue position (PENDING), flags, instruction block
  const all = seed("all_states") as unknown as { PENDING: string };
  await page.goto(`${UI_URL}/tasks/${all.PENDING}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="queue-pos"]').first()).toBeVisible();
  await expect(page.getByText("Parked pending row.")).toBeVisible();
  // mistral type scale (--text-title/--text-heading): page title 32px, section heading 24px.
  // RED at base: graphite declares 16px/14px.
  await expect(page.getByRole("heading", { level: 1 }).first()).toHaveCSS("font-size", "32px");
  await expect(page.getByRole("heading", { name: "Steps" })).toHaveCSS("font-size", "24px");
});

test("[TC-3.4] mvp TC-19.10 FR-48 presentation re-asserted on the modernized surfaces; strict-monochrome holds (chroma only in state tokens); task_list.spec.ts zero-diff", async ({ page }) => {
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await loginOperator(page);
  // the mvp leg's facts (task_list.spec.ts TC-19.10): the full FR-48 grid on /tasks and the
  // detail-page code presentation
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("row")).toHaveCount(20); // header + 19 FAILED rows
  await page.goto(`${UI_URL}/tasks/${ids.tasks.MODEL_PROVIDER_ERROR}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="fr48-code"]')).toContainText("MODEL_PROVIDER_ERROR");
  await expect(page.getByText(/FR-48/).first()).toBeVisible();
  // WORKER_INTERRUPTED presentation (UC-3-EC2): the copy, the flag, the created records and the
  // flagged approval step all stay fully visible on the restyled detail page
  await page.goto(`${UI_URL}/tasks/${ids.tasks.WORKER_INTERRUPTED}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="fr48-code"]')).toContainText("WORKER_INTERRUPTED");
  await expect(page.getByText("Interrupted; operator review required.")).toBeVisible();
  await expect(page.getByText(/worker interrupted mid-run; operator review required/i)).toBeVisible();
  await expect(page.getByText("Needs operator review").first()).toBeVisible();
  const created = page.locator('[data-testid="created-records"] li');
  await expect(created).toHaveCount(1);
  await expect(created.first()).toContainText("customer");
  await expect(created.first()).toContainText("7711");
  // the flagged step keeps its state rail + approval link: the approval resolved ('approved' after
  // approval_decide, per 0003_guards), which the trail maps to the rail-info state rail
  const flagged = page.locator('[data-testid="step-list"] > li').filter({ has: page.locator('a[href*="/approvals/"]') });
  await expect(flagged).toHaveCount(1);
  await expect(flagged.first()).toHaveClass(/\brail-info\b/);
  // computed-color audit (design.md strict monochrome): chromatic colors ONLY from state/accent
  // tokens, and the error/diff presentation (--state-err on the review flag) is actually used
  const { offenders, errUsed } = await chromaticAudit(page);
  expect(offenders, "chromatic colors outside the declared tokens").toEqual([]);
  expect(errUsed, "the error highlight must render in the state-err token").toBe(true);
  // (re-anchored from the graphite hex literal rgb(240,113,107) to a browser probe of the token:
  // declared characterization — green in both identity worlds; the identity assertions live in
  // mistral_identity.spec.ts, this leg only proves badge-err paints with --state-err)
  const errRgb = await page.evaluate(() => {
    const s = document.createElement("span");
    s.style.color = "var(--state-err-on)"; // the badge-err chip paints its -on ink (globals.css)
    document.body.appendChild(s);
    const rgb = getComputedStyle(s).color;
    s.remove();
    return rgb;
  });
  await expect(page.locator(".chip.badge-err").first()).toHaveCSS("color", errRgb);
  expectZeroDiff(["frontend/tests/e2e/task_list.spec.ts"]);
});

test("[TC-3.5] a PENDING task shows the extracting-indication header facts (Pending badge, queue position) with unchanged text under the new rhythm", async ({ page }) => {
  // UC-3-A1: the shipped header facts for a not-yet-extracted PENDING task — the status badge,
  // the queue position and the instruction block — render with content unchanged (FR-78). No text
  // was added or reworded at the restyle; the "params" of the payload are the extracted fields the
  // run has not produced yet, and nothing masquerades as a load failure or an empty trail.
  const ids = seed("all_states") as unknown as { PENDING: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.PENDING}`, { waitUntil: "domcontentloaded" });
  const badge = page.locator("h1 .badge").first();
  await expect(badge).toHaveText("Pending");
  // pending is the proposed (violet) state in the mistral identity — same map TC-2.4 asserts on rails
  await expect(badge).toHaveClass(/badge-proposed/);
  await expect(page.locator('[data-testid="queue-pos"]').first()).toHaveText(/#\d+/);
  await expect(page.getByText("Parked pending row.")).toBeVisible();
  await expect(page.getByRole("heading", { name: "Steps" })).toBeVisible();
  // an empty-but-loaded trail is NOT the error fingerprint and no skeleton lingers
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.locator(".skeleton")).toHaveCount(0);
});

test("[TC-3.6] mvp TC-19.5 re-asserted under the new visuals: an api outage flips the poll status to Reconnecting…, recovery returns the trail with no skeleton and no reload", async ({ page }) => {
  // Suite-reference case for mvp TC-19.5 (frontend/tests/e2e/task_detail.spec.ts) — the same
  // outage/recovery behavior observed against the modernized page: cursor fetch loses nothing,
  // skeletons are first-fetch only (TC-11.2 boundary), nothing re-mounts.
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  const status = page.locator('[data-testid="poll-status"]');
  await expect(status).toContainText(/live/i);
  // poll-status is live from mount — wait for the trail itself to land before capturing the count
  await expect(page.locator('[data-testid="step-list"] > li').first()).toBeVisible();
  const before = await page.locator('[data-testid="step-list"] > li').count();
  runSeed(["kill", "api"]);
  await expect(status).toContainText(/reconnecting/i, { timeout: 20_000 });
  // a polling failure must NEVER flip the loaded surface to the FR-75 error state or a skeleton
  await expect(page.locator(".error-state")).toHaveCount(0);
  await expect(page.locator(".skeleton")).toHaveCount(0);
  runSeed(["restart", "api"]);
  await expect(status).toContainText(/live/i, { timeout: 60_000 });
  await expect(page.locator('[data-testid="step-list"] > li')).toHaveCount(before); // lost nothing
  await expect(page).toHaveURL(new RegExp(`/tasks/${ids.running}`)); // no reload happened
  expectZeroDiff(["frontend/tests/e2e/task_detail.spec.ts"]);
});

test("[TC-3.7] a failed first detail fetch renders the FR-75 error state with retry — never an empty step trail", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await loginOperator(page);
  await page.route(`**/api/tasks/${ids.running}*`, (route) =>
    route.request().method() === "GET"
      ? route.fulfill({
          status: 500,
          contentType: "application/json",
          body: JSON.stringify({ error: { code: "INTERNAL", message: "injected fault" } }),
        })
      : route.fallback(),
  );
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("alert").filter({ hasText: "not an empty step trail" })).toBeVisible();
  await expect(page.locator(".error-state")).toBeVisible(); // the FR-75 rail fingerprint
  await expect(page.locator(".error-state")).toHaveCSS("border-left-width", "3px");
  // the empty-trail selector set is absent: a failure never masquerades as a trail that ran dry
  await expect(page.locator('[data-testid="step-list"]')).toHaveCount(0);
  await expect(page.locator(".skeleton")).toHaveCount(0);
  // retry control: a state bump through the existing fetch path — no location.reload
  await page.unroute(`**/api/tasks/${ids.running}*`);
  await page.getByRole("button", { name: /^Retry$/ }).click();
  await expect(page.getByText("Create an invoice for Beta Heating Ltd with the annual service amount.")).toBeVisible();
  await expect(page.locator('[data-testid="step-list"]')).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
  expect(page.url()).toContain(`/tasks/${ids.running}`);
});

test("[TC-3.8] mvp TC-19.8 re-asserted: the 40-step trail renders, scrolls in the sticky/space-token layout, order preserved; task_list.spec.ts zero-diff", async ({ page }) => {
  const ids = seed("steps40") as unknown as { task: string };
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[data-testid="step-list"] > li')).toHaveCount(40);
  await expect(page.locator('[data-testid="step-list"] > li').first()).toContainText("#1");
  await expect(page.locator('[data-testid="step-list"] > li').last()).toContainText("#40");
  // FR-72: the trail lives in the shared scroll utility and actually scrolls
  const scroller = page.locator(".table-scroll").filter({ has: page.locator('[data-testid="step-list"]') });
  await expect(scroller).toHaveCount(1);
  const scrollable = await scroller.evaluate((el) => el.scrollHeight > el.clientHeight);
  expect(scrollable).toBe(true);
  expectZeroDiff(["frontend/tests/e2e/task_list.spec.ts"]);
});
