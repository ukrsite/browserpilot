import { test, expect, type Page, type Route } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, seed, runSeed, REPO, UI_URL, OLIVIA_PASSWORD } from "./helpers/login";

// ui-modernization Slice 9 — accessibility and evidence-chain suite.
// Cases: docs/qa/ui-modernization_test_cases.md TC-5.1, TC-5.2, TC-5.3, TC-5.4, TC-5.5,
// TC-12.3, TC-12.4. TC-5.5 pins a11y.spec.ts (mvp TC-N.20) byte-identical to base; the
// UNMODIFIED a11y run itself is an unconsumed evidence leg of the same stack (plan §0.5-2).

const BASE = "58e14d6";

function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to base ${BASE} (condition 6 / NFR-24)`).toBe(0);
}

function mergeArtifact(key: string, data: Record<string, unknown>): void {
  const dir = path.join(REPO, "reports");
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, "ac34-contrast.json");
  let doc: Record<string, unknown> = {};
  if (fs.existsSync(file)) {
    try {
      doc = JSON.parse(fs.readFileSync(file, "utf8")) as Record<string, unknown>;
    } catch {
      doc = {};
    }
  }
  doc[key] = { ...data, recorded_at_utc: new Date().toISOString() };
  fs.writeFileSync(file, `${JSON.stringify(doc, null, 2)}\n`);
}

const CONTRAST_FN = `
  const parse = (c) => {
    const m = String(c).match(/rgba?\\(([^)]+)\\)/);
    if (m) { const p = m[1].split(",").map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2] }; }
    const h = String(c).trim().match(/^#([0-9a-fA-F]{3,8})$/);
    if (h) { let s = h[1]; if (s.length === 3) s = s.split("").map((x) => x + x).join("");
      return { r: parseInt(s.slice(0, 2), 16), g: parseInt(s.slice(2, 4), 16), b: parseInt(s.slice(4, 6), 16) }; }
    // oklch tokens (mistral identity): converted in-page, OKLab -> linear sRGB -> 0-255 channels.
    const ok = String(c).trim().match(/^oklch\\(\\s*([\\d.]+)(%?)\\s+([\\d.]+)\\s+([\\d.]+)/);
    if (ok) {
      const L = parseFloat(ok[1]) / (ok[2] ? 100 : 1), C = parseFloat(ok[3]), H = parseFloat(ok[4]) * Math.PI / 180;
      const a = C * Math.cos(H), b = C * Math.sin(H);
      const l = Math.pow(L + 0.3963377774 * a + 0.2158037573 * b, 3);
      const mm = Math.pow(L - 0.1055613458 * a - 0.0638541728 * b, 3);
      const s = Math.pow(L - 0.0894841775 * a - 1.2914855480 * b, 3);
      const enc = (x) => { const y = Math.min(1, Math.max(0, x)); return 255 * (y <= 0.0031308 ? 12.92 * y : 1.055 * Math.pow(y, 1 / 2.4) - 0.055); };
      return { r: enc(4.0767416621 * l - 3.3077115913 * mm + 0.2309699292 * s), g: enc(-1.2684380046 * l + 2.6097574011 * mm - 0.3413193965 * s), b: enc(-0.0041960863 * l - 0.7034186147 * mm + 1.7076147010 * s) };
    }
    return { r: 0, g: 0, b: 0 };
  };
  const lum = (c) => { const f = (x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const cr = (a, b) => { const la = lum(a), lb = lum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
`;

// ---------------------------------------------------------------- keyboard-only walkthrough

type Stop = { tag: string; text: string; zone: "skip" | "main" | "nav" | "other" };

async function activeStop(page: Page): Promise<Stop> {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el || el === document.body) return { tag: "body", text: "", zone: "other" as const };
    const text = (el.textContent ?? (el as HTMLInputElement).value ?? "").trim().slice(0, 40);
    let zone: Stop["zone"] = "main";
    if (el.classList?.contains("skip-link")) zone = "skip";
    else if (el.closest?.("header.nav")) zone = "nav";
    else if (!el.closest?.("main")) zone = "other";
    return { tag: el.tagName.toLowerCase(), text, zone };
  });
}

/** Tab until the focused element matches `${tag} ${text}`; fail-closed with the stops seen. */
async function tabUntil(page: Page, re: RegExp, max = 80): Promise<Stop[]> {
  const seen: Stop[] = [];
  for (let i = 0; i < max; i += 1) {
    await page.keyboard.press("Tab");
    const s = await activeStop(page);
    seen.push(s);
    if (re.test(`${s.tag} ${s.text}`)) return seen;
  }
  throw new Error(`Tab never reached /${re.source}/; stops: ${JSON.stringify(seen)}`);
}

/** FR-77 invariant: skip link first (where the page has one); every content stop precedes every nav stop. */
async function checkTabOrder(page: Page, hasSkipLink: boolean): Promise<void> {
  // start the cycle from the document top: after an SPA navigation focus rests on the link that
  // triggered it, and Chrome keeps the sequential-navigation starting point even after blur(), so a
  // plain blur would resume the cycle mid-nav. Focus <body> itself (transient tabindex -1) to move
  // the starting point to the document root — the order under test (FR-77) is a DOM property.
  await page.evaluate(() => {
    (document.activeElement as HTMLElement | null)?.blur?.();
    const b = document.body;
    const prev = b.getAttribute("tabindex");
    b.setAttribute("tabindex", "-1");
    b.focus();
    if (prev === null) b.removeAttribute("tabindex");
    else b.setAttribute("tabindex", prev);
  });
  const stops: Stop[] = [];
  let first: Stop | null = null;
  for (let i = 0; i < 120; i += 1) {
    await page.keyboard.press("Tab");
    const s = await activeStop(page);
    if (first && s.tag === first.tag && s.text === first.text && s.zone === first.zone) break; // full cycle
    if (!first) first = s;
    stops.push(s);
  }
  expect(stops.length, "tab cycle never returned (or the page has < 2 stops — vacuous)").toBeGreaterThan(1);
  if (hasSkipLink) expect(stops[0].zone, "first Tab did not land on the skip link").toBe("skip");
  const navIdx = stops.map((s, i) => (s.zone === "nav" ? i : -1)).filter((i) => i >= 0);
  const mainIdx = stops.map((s, i) => (s.zone === "main" ? i : -1)).filter((i) => i >= 0);
  expect(navIdx.length, "no nav stops in the tab cycle (vacuous)").toBeGreaterThan(0);
  expect(mainIdx.length, "no content stops in the tab cycle (vacuous)").toBeGreaterThan(0);
  expect(
    Math.min(...navIdx) > Math.max(...mainIdx),
    `FR-77 violated: first nav stop ${Math.min(...navIdx)} precedes last content stop ${Math.max(...mainIdx)}`,
  ).toBe(true);
}

/** The scripted AC-36 walkthrough; used by TC-5.1 and repeated identically by TC-5.4 under reduce. */
async function walkthrough(page: Page, ids: Record<string, string>, sampleFocusTiming: boolean): Promise<string[]> {
  const marks: string[] = [];
  const focusDur = async (label: string): Promise<void> => {
    if (!sampleFocusTiming) return;
    const d = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      return el ? getComputedStyle(el).transitionDuration : "0s";
    });
    for (const part of d.split(",")) {
      const secs = part.trim().endsWith("ms") ? parseFloat(part) / 1000 : parseFloat(part);
      expect(secs, `${label}: focus transition not instant under reduce (${d})`).toBeLessThanOrEqual(0.01);
    }
  };

  // 1. login, keyboard-only: Tab to the username field, fill, Tab, fill, Tab to submit, Enter
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await tabUntil(page, /^input /);
  await page.keyboard.type("olivia");
  await page.keyboard.press("Tab");
  await focusDur("login password field");
  await page.keyboard.type(OLIVIA_PASSWORD);
  await page.keyboard.press("Tab"); // to the Log in button
  await page.keyboard.press("Enter");
  await page.waitForURL(/\/tasks$/, { timeout: 30_000 });
  marks.push("logged-in");

  // 2. the list page: first Tab = skip link; Shift+Tab wraps backwards into the trailing nav; order check
  await expect(page.locator("table.grid")).toBeVisible({ timeout: 15_000 });
  await page.keyboard.press("Tab");
  await focusDur("tasks skip link");
  expect((await activeStop(page)).zone).toBe("skip");
  await page.keyboard.press("Shift+Tab"); // leave the skip link backwards — focus exits web content
  // FR-77 "skip link first" is a DOM-order property, not a browser wrap behavior (Shift+Tab from the
  // first tabbable element leaves the document; activeElement lands on body). Prove the DOM order:
  // the first tabbable element in document order IS the skip link. The checkTabOrder cycle below
  // starts from here and asserts forward order skip → content → nav.
  const skipIsFirst = await page.evaluate(() => {
    const sel = "a[href],button,input,textarea,select,summary,[tabindex]:not([tabindex='-1'])";
    const tabbables = [...document.querySelectorAll(sel)].filter((el) => {
      const h = el as HTMLElement;
      return !h.hasAttribute("disabled") && h.tabIndex >= 0 && h.getClientRects().length > 0;
    });
    return tabbables[0]?.classList?.contains("skip-link") === true;
  });
  expect(skipIsFirst, "the skip link is not the first tabbable element in document order (FR-77)").toBe(true);
  await checkTabOrder(page, true);

  // 3. /tasks/new: Tab to the textarea, type, Escape (must not break the form), Tab to submit, Enter
  await tabUntil(page, /^a New task$/);
  await page.keyboard.press("Enter");
  await page.waitForURL(/\/tasks\/new$/, { timeout: 15_000 });
  await tabUntil(page, /^textarea /);
  await page.keyboard.type("Keyboard walkthrough task: create a customer for Acme Facilities.");
  await page.keyboard.press("Escape");
  expect(await page.evaluate(() => (document.activeElement as HTMLTextAreaElement).value)).toContain("Acme Facilities");
  await tabUntil(page, /^button /, 12);
  await page.keyboard.press("Enter");
  await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 30_000 });
  await expect(page.getByText(/pending|queued/i).first()).toBeVisible({ timeout: 15_000 });
  marks.push("submitted");

  // 4. approve from /approvals: nav link -> queue -> row link -> detail -> Approve button -> Enter
  await tabUntil(page, /^a Approvals$/);
  await page.keyboard.press("Enter");
  await page.waitForURL(/\/approvals$/, { timeout: 15_000 });
  await expect(page.locator("table.grid")).toBeVisible({ timeout: 15_000 });
  await checkTabOrder(page, false);
  await tabUntil(page, /^a .*Beta Heating/); // the seeded approval row link (its summary text)
  await focusDur("approval row link");
  await page.keyboard.press("Enter");
  await page.waitForURL(new RegExp(`/approvals/${ids.approval}$`), { timeout: 15_000 });
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeVisible({ timeout: 30_000 });
  await tabUntil(page, /^button Approve/);
  const req = page.waitForRequest((r) => r.url().includes("/decision"), { timeout: 30_000 });
  await page.keyboard.press("Enter");
  await req;
  await expect(page.getByText(/Approved/).first()).toBeVisible({ timeout: 15_000 });
  marks.push("approved");

  // 5. verification report of the SUCCEEDED task: nav Tasks -> row -> detail -> report link -> report
  await tabUntil(page, /^a Tasks$/);
  await page.keyboard.press("Enter");
  await page.waitForURL(/\/tasks$/, { timeout: 15_000 });
  await expect(page.locator("table.grid")).toBeVisible({ timeout: 15_000 });
  await tabUntil(page, /^a Succeeded display row\.$/);
  await page.keyboard.press("Enter");
  await expect(page.getByRole("link", { name: "Open verification report" })).toBeVisible({ timeout: 30_000 });
  await tabUntil(page, /^a Open verification report$/);
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("report-verdict")).toBeVisible({ timeout: 15_000 });
  marks.push("verification");
  return marks;
}

test("[TC-5.1] scripted keyboard-only AC-36 walkthrough completes with FR-77 tab order", async ({ page }) => {
  test.setTimeout(600_000);
  runSeed(["cancel-live"]);
  const ids = seed("all_states") as unknown as Record<string, string>;
  const marks = await walkthrough(page, ids, false);
  expect(marks).toEqual(["logged-in", "submitted", "approved", "verification"]);
});

test("[TC-5.2] every focused control on all eight routes shows the uniform 2px solid accent ring", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  // the working tree, not HEAD: this slice's token flip is uncommitted until S1 commits
  const tokensSrc = fs.readFileSync(path.join(REPO, "frontend/src/styles/tokens.css"), "utf8");
  // mistral-redesign S1 re-anchor: the accent declaration must be oklch (RED at base — graphite
  // declares #7fb3ff), and the ring comparison is serialized by the BROWSER: the declared oklch
  // TEXT is painted onto a throwaway span and its computed rgb is the expected outline color —
  // exact browser-vs-browser equality, no node-side color math, no tolerance.
  const declared = /--accent:\s*(oklch\([^)]*\))/.exec(tokensSrc)?.[1] ?? "";
  expect(declared, "tokens.css must declare --accent as an oklch color").not.toBe("");
  const ringColor = await page.evaluate((decl) => {
    const s = document.createElement("span");
    s.style.color = decl;
    document.body.appendChild(s);
    const rgb = getComputedStyle(s).color;
    s.remove();
    return rgb;
  }, declared);

  const routes: string[] = [
    "/login",
    "/tasks",
    "/tasks/new",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ];
  for (let i = 0; i < routes.length; i += 1) {
    if (i > 0) await loginOperator(page); // route 0 (/login) is checked pre-auth on the fresh fixture page
    await page.goto(`${UI_URL}${routes[i]}`, { waitUntil: "load" });
    await page.waitForTimeout(250);
    let seen = 0;
    for (let j = 0; j < 40; j += 1) {
      await page.keyboard.press("Tab");
      const st = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el || el === document.body) return null;
        const tag = el.tagName.toLowerCase();
        const cs = getComputedStyle(el);
        return {
          tag,
          interactive: ["a", "button", "input", "textarea", "select"].includes(tag),
          w: cs.outlineWidth,
          sty: cs.outlineStyle,
          c: cs.outlineColor,
          cls: String(el.className),
        };
      });
      if (!st || !st.interactive) continue; // non-control focusables (scroll regions) carry no ring by design
      seen += 1;
      expect(parseFloat(st.w), `${routes[i]}: focused ${st.tag} outline width is not 2px (${st.w})`).toBe(2);
      expect(st.sty, `${routes[i]}: focused ${st.tag} outline is not solid (${st.sty})`).toBe("solid");
      // the approval decision pair carries the card's state-tinted ring (TC-4.6, mistral S3), not --accent
      if (!st.cls.includes("decision-")) {
        expect(st.c, `${routes[i]}: focused ${st.tag} ring color ${st.c} is not the --accent token`).toBe(ringColor);
      }
    }
    expect(seen, `${routes[i]}: no interactive controls were tabbed through (vacuous)`).toBeGreaterThan(0);
  }
});

test("[TC-5.3] zero focus-killing rules in the served CSSOM or introduced by the feature diff", async ({ page }) => {
  await loginOperator(page);
  const scan = `(() => {
    const bad = [];
    const walk = (rules) => {
      for (const r of rules) {
        // check selectorText before recursing: modern Chrome exposes cssRules on plain style rules
        // (CSS Nesting), so recursing-with-continue first would skip every real rule.
        if (!r.selectorText || !/:focus(-visible)?/.test(r.selectorText)) {
          if (r.cssRules) walk(r.cssRules);
          continue;
        }
        const t = r.style ? r.style.cssText : "";
        if (/outline\\s*:\\s*(none|0|transparent)/i.test(t) || /outline-style\\s*:\\s*none/i.test(t)) {
          bad.push({ selector: r.selectorText, css: t.slice(0, 200) });
        }
      }
    };
    for (const sheet of document.styleSheets) {
      try { walk(sheet.cssRules); } catch (e) { bad.push({ selector: "inaccessible", css: String(e).slice(0, 120) }); }
    }
    return bad;
  })()`;
  const ids = seed("all_states") as unknown as Record<string, string>;
  for (const url of [
    "/login",
    "/tasks",
    "/tasks/new",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ]) {
    await page.goto(`${UI_URL}${url}`, { waitUntil: "load" });
    await page.waitForTimeout(200);
    const bad = await page.evaluate(scan);
    expect(bad, `${url}: a :focus rule removes the outline`).toEqual([]);
  }
  // static half: the feature diff must not have ADDED any outline-killing focus rule anywhere
  const diff = execFileSync("git", ["diff", BASE, "--", "frontend/src"], {
    cwd: REPO,
    encoding: "utf8",
    maxBuffer: 32 * 1024 * 1024,
  });
  const added = diff
    .split("\n")
    .filter((l) => l.startsWith("+") && !l.startsWith("+++"))
    .join("\n");
  expect(
    /:focus(-visible)?[^{]*\{[^}]*outline(-style)?\s*:\s*(none|0|transparent)/is.test(added),
    "the ui-modernization diff introduced an outline-killing :focus rule",
  ).toBe(false);
});

test("[TC-5.4] TC-5.1 repeated under prefers-reduced-motion: identical walkthrough, instant focus transitions", async ({ browser }) => {
  test.setTimeout(600_000);
  runSeed(["cancel-live"]);
  const ids = seed("all_states") as unknown as Record<string, string>;
  const ctx = await browser.newContext({ reducedMotion: "reduce" });
  const page = await ctx.newPage();
  const marks = await walkthrough(page, ids, true);
  expect(marks).toEqual(["logged-in", "submitted", "approved", "verification"]);
  await ctx.close();
});

test("[TC-5.5] a11y.spec.ts (mvp TC-N.20) is frozen — zero-diff to base; the unmodified run is the evidence leg", async () => {
  expectZeroDiff("frontend/tests/e2e/a11y.spec.ts");
});

// ------------------------------------------------------------------ TC-12.3 / TC-12.4

const CONSOLE_CELLS: { slug: string; url: (ids: Record<string, string>) => string }[] = [
  { slug: "login", url: () => "/login" },
  { slug: "tasks", url: () => "/tasks" },
  { slug: "tasks_new", url: () => "/tasks/new" },
  { slug: "task_detail", url: (ids) => `/tasks/${ids.SUCCEEDED}` },
  { slug: "task_verification", url: (ids) => `/tasks/${ids.SUCCEEDED}/verification` },
  { slug: "approvals", url: () => "/approvals" },
  { slug: "approval_detail", url: (ids) => `/approvals/${ids.approval}` },
  { slug: "audit", url: () => "/audit" },
];

test("[TC-12.3] zero new axe violations per cell vs the base baselines; AC-34 contrast artifact recorded", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  const cells: Record<string, { new: string[]; current: string[]; base: string[] }> = {};
  let checkedLoginPreAuth = false;
  for (const cell of CONSOLE_CELLS) {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: width === 375 ? 812 : 800 });
      if (cell.slug === "login" && !checkedLoginPreAuth) {
        await page.goto(`${UI_URL}/login`, { waitUntil: "load" }); // the pre-auth login page, first pass only
        checkedLoginPreAuth = true;
      } else {
        await loginOperator(page);
        await page.goto(`${UI_URL}${cell.url(ids)}`, { waitUntil: "load" });
      }
      await page.waitForTimeout(300);
      const results = await new AxeBuilder({ page }).analyze();
      const current = results.violations
        .filter((v) => v.impact === "serious" || v.impact === "critical")
        .map((v) => v.id);
      const baseFile = path.join(
        REPO,
        "docs/design/ui-modernization/baselines/before",
        `${cell.slug}-${width}.json`,
      );
      expect(fs.existsSync(baseFile), `missing base artifact ${baseFile} (TC-12.1 capture manifest)`).toBe(true);
      const baseDoc = JSON.parse(fs.readFileSync(baseFile, "utf8")) as {
        axe?: { violations?: { id: string }[] };
      };
      const base = (baseDoc.axe?.violations ?? []).map((v) => v.id);
      const fresh = [...new Set(current)].filter((id) => !base.includes(id));
      cells[`${cell.slug}@${width}`] = { new: fresh, current, base };
      expect(fresh, `NEW axe violations on ${cell.slug} @${width}px: ${fresh.join(", ")}`).toEqual([]);
    }
  }
  // AC-34 contrast artifact — self-contained re-record of the console pairs from the live surface
  // (cross-file test ordering is not guaranteed, so this never depends on the other spec running).
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const got = await page.evaluate(`(() => {
    ${CONTRAST_FN}
    const root = getComputedStyle(document.documentElement);
    const tok = (n) => root.getPropertyValue(n).trim();
    const body = getComputedStyle(document.body);
    const out = {};
    out["body-on-bg"] = { r: cr(parse(body.color), parse(body.backgroundColor)), min: 4.5 };
    for (const fam of ["ok", "warn", "err", "info", "neutral"]) {
      const st = tok("--state-" + fam), on = tok("--state-" + fam + "-on"), tint = tok("--state-" + fam + "-tint");
      // the designed text pair: the -on ink reads on its tint (contrast.json state.*.on-text-on-tint)
      out[fam + "-on-on-tint"] = { r: cr(parse(on), parse(tint)), min: 4.5 };
      // Condition-8 fallback (contrast.json mechanism): the hue itself is NOT a text color on its tint
      // (warn reads 3.35:1); the reading color is the -on ink asserted above. The hue keeps the 3:1 UI floor.
      out[fam + "text-vs-tint"] = { r: cr(parse(st), parse(tint)), min: 3 };
      out[fam + "rail-vs-surface"] = { r: cr(parse(st), parse(tok("--surface"))), min: 3 };
    }
    return out;
  })()`);
  const pairs: Record<string, number> = {};
  for (const [k, v] of Object.entries(got as Record<string, { r: number; min: number }>)) {
    expect(v.r, `AC-34 pair ${k} measured ${v.r.toFixed(2)}:1, floor ${v.min}:1`).toBeGreaterThanOrEqual(v.min);
    pairs[k] = Math.round(v.r * 100) / 100;
  }
  mergeArtifact("axe_12_3", { tc: "TC-12.3", cells });
  mergeArtifact("contrast_12_3", { tc: "TC-12.3", pairs });
});

test("[TC-12.4] reduced-motion swaps are presence-only on every async surface; skeleton motion uses only declared tokens", async ({ browser }) => {
  runSeed(["cancel-live"]);
  const ids = seed("all_states") as unknown as Record<string, string>;
  const surfaces: { label: string; url: string; glob: string; drive: (u: URL) => boolean; content: string }[] = [
    { label: "tasks list", url: "/tasks", glob: "**/api/tasks**", drive: (u) => /\/api\/tasks(\?|$)/.test(u.pathname), content: "table.grid" },
    { label: "task detail", url: `/tasks/${ids.RUNNING}`, glob: "**/api/tasks/**", drive: (u) => /^\/api\/tasks\/[^/]+$/.test(u.pathname), content: "[data-testid='step-list']" },
    { label: "approvals list", url: "/approvals", glob: "**/api/approvals**", drive: (u) => /\/api\/approvals(\?|$)/.test(u.pathname), content: "table.grid" },
    { label: "approval detail", url: `/approvals/${ids.approval}`, glob: "**/api/approvals/**", drive: (u) => /^\/api\/approvals\/[^/]+$/.test(u.pathname), content: "section.card" },
    { label: "audit", url: "/audit", glob: "**/api/audit**", drive: (u) => /\/api\/audit(\?|$)/.test(u.pathname), content: "table.grid" },
    { label: "verification", url: `/tasks/${ids.SUCCEEDED}/verification`, glob: "**/api/tasks/**", drive: (u) => /\/api\/tasks\/[^/]+\/verification$/.test(u.pathname), content: "[data-testid='report-verdict']" },
  ];

  const ctx = await browser.newContext({ reducedMotion: "reduce" });
  const page = await ctx.newPage();
  await loginOperator(page);
  for (const s of surfaces) {
    let armed = true;
    await page.route(s.glob, async (route: Route) => {
      if (route.request().method() !== "GET" || !s.drive(new URL(route.request().url()))) {
        return void route.fallback();
      }
      if (armed) {
        armed = false;
        await new Promise((res) => setTimeout(res, 1200)); // hold the first drive fetch so the skeleton is observable
      }
      return void route.fallback();
    });
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    // double-frame recorder: every animation frame — skeleton present? content present? anything
    // painted at a fractional opacity? (AC-37: under reduce a swap is presence-only, never cross-faded)
    await page.evaluate((sel) => {
      const w = window as unknown as { __frames?: { sk: number; ct: number; mid: boolean }[]; __rec?: number };
      w.__frames = [];
      const sample = () => {
        const sk = document.querySelectorAll(".skeleton,[aria-busy]").length;
        const ct = document.querySelectorAll(sel).length;
        let mid = false;
        for (const el of Array.from(document.querySelectorAll("main .skeleton, main table, main section.card, main ul, main pre"))) {
          const op = parseFloat(getComputedStyle(el).opacity);
          if (op > 0.02 && op < 0.98) mid = true;
        }
        w.__frames?.push({ sk, ct, mid });
        w.__rec = requestAnimationFrame(sample);
      };
      sample();
    }, s.content);
    await expect(page.locator(s.content).first()).toBeVisible({ timeout: 20_000 });
    await page.waitForTimeout(400);
    const frames = await page.evaluate(() => {
      const w = window as unknown as { __frames: { sk: number; ct: number; mid: boolean }[]; __rec?: number };
      if (w.__rec !== undefined) cancelAnimationFrame(w.__rec);
      return w.__frames;
    });
    await page.unroute(s.glob);
    expect(frames.some((f) => f.sk > 0 && f.ct === 0), `${s.label}: never observed a skeleton-only frame`).toBe(true);
    expect(frames.some((f) => f.sk === 0 && f.ct > 0), `${s.label}: never observed a content-only frame (vacuous)`).toBe(true);
    const both = frames.filter((f) => f.sk > 0 && f.ct > 0);
    expect(both.length, `${s.label}: ${both.length} frames show skeleton AND content (an in-between state)`).toBe(0);
    expect(frames.some((f) => f.mid), `${s.label}: an element painted at a fractional opacity mid-swap`).toBe(false);
  }
  await ctx.close();

  // motion-enabled half: the .skeleton CSSOM rule animates through the declared tokens only
  const page2 = await browser.newPage();
  await loginOperator(page2);
  await page2.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const skelRules = await page2.evaluate(`(() => {
    const hits = [];
    const walk = (rules) => {
      for (const r of rules) {
        // selectorText first: modern Chrome exposes cssRules on plain style rules (CSS Nesting),
        // so a cssRules-truthy shortcut with continue skips every real rule.
        if (r.selectorText && r.selectorText.includes(".skeleton")) hits.push(r.cssText.slice(0, 400));
        if (r.cssRules) walk(r.cssRules);
      }
    };
    for (const sheet of document.styleSheets) { try { walk(sheet.cssRules); } catch { /* cross-origin sheet — none here */ } }
    return hits;
  })()`);
  const animRules = (skelRules as string[]).filter((t) => /animation/i.test(t));
  expect(animRules.length, "no .skeleton animation rule found in the CSSOM").toBeGreaterThan(0);
  for (const rule of animRules) {
    // the reduced-motion off-switch is token-free by design — Chrome may serialize `animation: none`
    // either raw or as the fully expanded longhand list ending in the none animation-name
    if (/animation:\s*none\b/.test(rule) || /running none\b/.test(rule)) continue;
    expect(rule, `skeleton animation must reference the duration token: ${rule}`).toContain("var(--duration-");
    expect(rule, `skeleton animation must reference the easing token: ${rule}`).toContain("var(--ease-");
    const decl = /animation[^;]*;/.exec(rule)?.[0] ?? "";
    expect(
      /\d+(\.\d+)?(ms|s)\b/.test(decl.replace(/var\(--duration-\w+\)/g, "")),
      `raw timing literal in the skeleton animation: ${decl}`,
    ).toBe(false);
  }
  await page2.close();
});
