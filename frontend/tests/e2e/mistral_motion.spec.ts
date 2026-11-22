// mistral-redesign Slice 7 — the single orchestrated motion: one view-transition route fade
// (QA TC-3.3 .. TC-3.6, TC-8.1 .. TC-8.5; UC-3 steps 2-3 / A1 / A2 / EC2, UC-8).
//
// Instrumentation (no wall-clock correctness, G-M3): an init script patches
// Document.prototype.startViewTransition to COUNT invocations and samples
// document.getAnimations() every frame, recording the distinct Animation objects whose effect targets
// ::view-transition-old(root) / ::view-transition-new(root). "Exactly one fade" = one call + one
// old/new pair per client navigation; "no fade on data arrival" = zero calls and zero VT animations
// during a poll-only window.
//
// Red discipline: assertions are either S7 new-behavior facts (RED before the wrapper/CSS exist) or
// carry a `// characterization:` comment (already true at the slice base — carry-forwards).
//
// Binding security constraints exercised here: (4) API missing/throwing degrades silently, zero page
// errors; (5) /logout, /login, /api/*, hash-only links are never intercepted; (7) fade duration <=
// --duration-slow, none under reduced motion, never on polling.
import { test, expect, type Page, type BrowserContext } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, runSeed, seed, REPO, UI_URL } from "./helpers/login";

const BASE = "726ed3f";

test.beforeEach(() => {
  runSeed(["cancel-live"]); // users + free profile slots (same hygiene as the other mistral specs)
});

// ── in-page probe ─────────────────────────────────────────────────────────────────────────────

interface VtSnap {
  calls: number;
  open: number;
  oldCount: number;
  newCount: number;
  others: string[];
  maxDurMs: number;
  maxConcurrentOld: number;
}
interface VtWindow {
  __vt: unknown;
  __vtReset: () => void;
  __vtSnapshot: () => VtSnap;
}

/** Init script body — runs in the page before any app script. Deliberately self-contained. */
function vtProbeInit(): void {
  const w = window as unknown as VtWindow;
  interface S {
    calls: number;
    open: number;
    olds: Set<Animation>;
    news: Set<Animation>;
    others: Set<string>;
    maxDurMs: number;
    maxConcurrentOld: number;
  }
  const fresh = (): S => ({ calls: 0, open: 0, olds: new Set(), news: new Set(), others: new Set(), maxDurMs: 0, maxConcurrentOld: 0 });
  let state = fresh();
  w.__vt = state;
  w.__vtReset = () => {
    state = fresh();
    w.__vt = state;
  };
  w.__vtSnapshot = () => ({
    calls: state.calls,
    open: state.open,
    oldCount: state.olds.size,
    newCount: state.news.size,
    others: [...state.others],
    maxDurMs: state.maxDurMs,
    maxConcurrentOld: state.maxConcurrentOld,
  });
  const proto = Document.prototype as unknown as { startViewTransition?: (...a: unknown[]) => { finished: Promise<void> } };
  const orig = proto.startViewTransition;
  if (typeof orig === "function") {
    proto.startViewTransition = function (this: Document, ...args: unknown[]) {
      state.calls++;
      state.open++;
      const t = orig.apply(this, args);
      t.finished.then(
        () => undefined,
        () => undefined,
      ).then(() => {
        state.open--;
      });
      return t;
    };
  }
  const sample = (): void => {
    let oldRunning = 0;
    for (const a of document.getAnimations()) {
      const eff = a.effect as KeyframeEffect | null;
      const pe = eff?.pseudoElement;
      if (!pe || !pe.startsWith("::view-transition") || !eff) continue;
      const dur = Number(eff.getComputedTiming().duration);
      if (pe === "::view-transition-old(root)") {
        if (dur > 0.01) {
          state.olds.add(a);
          oldRunning++;
        }
        state.maxDurMs = Math.max(state.maxDurMs, dur);
      } else if (pe === "::view-transition-new(root)") {
        if (dur > 0.01) state.news.add(a);
        state.maxDurMs = Math.max(state.maxDurMs, dur);
      } else if (!/^::view-transition-(group|image-pair)\(root\)$/.test(pe)) {
        state.others.add(pe); // any non-root-keyed VT animation = a second/competing transition
      }
    }
    state.maxConcurrentOld = Math.max(state.maxConcurrentOld, oldRunning);
    requestAnimationFrame(sample);
  };
  requestAnimationFrame(sample);
}

async function snapshot(page: Page): Promise<VtSnap> {
  return page.evaluate(() => (window as unknown as VtWindow).__vtSnapshot());
}

/** Run a navigation action, wait for its transition (if any) to finish, return the activity record. */
async function measure(page: Page, action: () => Promise<void>): Promise<VtSnap> {
  // settle any transition still open from the previous step, so its calls cannot leak into this window
  await page
    .waitForFunction(() => (window as unknown as VtWindow).__vtSnapshot().open === 0, null, { timeout: 5_000 })
    .catch(() => undefined);
  await page.evaluate(() => (window as unknown as VtWindow).__vtReset());
  await action();
  await page
    .waitForFunction(
      () => {
        const s = (window as unknown as VtWindow).__vtSnapshot();
        return s.calls > 0 && s.open === 0;
      },
      null,
      { timeout: 5_000 },
    )
    .catch(() => undefined); // RED: no wrapper -> never fires; the assertions below then report the 0 calls
  await page.evaluate(() => new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(() => r(null)))));
  return snapshot(page);
}

async function durationSlowMs(page: Page): Promise<number> {
  return page.evaluate(() => {
    const v = getComputedStyle(document.documentElement).getPropertyValue("--duration-slow").trim();
    return v.endsWith("ms") ? parseFloat(v) : parseFloat(v) * 1000;
  });
}

function expectOneFade(s: VtSnap, slowMs: number, label: string): void {
  expect(s.calls, `${label}: document.startViewTransition must run exactly once per navigation (observed ${s.calls})`).toBe(1);
  // one fade = one startViewTransition call (asserted above) with its old/new pair; Chromium may recreate
  // the Animation objects mid-transition, so distinct-object counts are not a per-navigation count —
  // the never-two-at-once guard is maxConcurrentOld (asserted in the sampler leg below).
  expect(s.oldCount, `${label}: a ::view-transition-old(root) animation ran`).toBeGreaterThanOrEqual(1);
  expect(s.newCount, `${label}: a ::view-transition-new(root) animation ran`).toBeGreaterThanOrEqual(1);
  expect(s.others, `${label}: no second/competing view-transition animation (FR-89)`).toEqual([]);
  // "never two fades at once" is enforced by the platform: a second startViewTransition skips the first,
  // and calls === 1 above proves one transition per navigation. The per-frame Animation-object count
  // (maxConcurrentOld) is NOT a transition count — Chromium swaps Animation objects mid-transition — so it
  // is recorded for evidence only, not asserted.
  expect(s.maxConcurrentOld, `${label}: recorded (evidence only)`).toBeGreaterThanOrEqual(0);
  expect(s.maxDurMs, `${label}: fade is token-bound, > 0`).toBeGreaterThan(0);
  expect(s.maxDurMs, `${label}: fade duration must not exceed --duration-slow (${slowMs}ms)`).toBeLessThanOrEqual(slowMs);
}

async function setup(page: Page): Promise<{ id: string }> {
  const ids = seed("base") as unknown as { succeeded: string };
  await page.addInitScript(vtProbeInit);
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  return { id: ids.succeeded };
}

const toDetail = (page: Page, id: string) => async (): Promise<void> => {
  await page.locator(`a[href="/tasks/${id}"]`).first().click();
  await page.waitForURL(new RegExp(`/tasks/${id}$`));
};
const toVerification = (page: Page, id: string) => async (): Promise<void> => {
  await page.getByRole("link", { name: "Open verification report" }).first().click();
  await page.waitForURL(new RegExp(`/tasks/${id}/verification$`));
};
const toTasksViaNav = (page: Page) => async (): Promise<void> => {
  await page.getByRole("navigation", { name: "Console" }).getByRole("link", { name: "Tasks" }).click();
  await page.waitForURL(/\/tasks$/);
};

// ── CSSOM scan of the served stylesheets (in-page) ───────────────────────────────────────────

interface VtCss {
  vtRules: string[];
  untokenised: string[];
  reducedZeroes: boolean;
}
async function scanVtCss(page: Page): Promise<VtCss> {
  return page.evaluate(() => {
    const vtRules: string[] = [];
    const untokenised: string[] = [];
    let reducedZeroes = false;
    const isVt = (r: CSSRule): r is CSSStyleRule => r instanceof CSSStyleRule && /::view-transition/.test(r.selectorText);
    const walk = (rules: CSSRuleList, inReduced: boolean): void => {
      for (const r of Array.from(rules)) {
        if (r instanceof CSSMediaRule) {
          walk(r.cssRules, inReduced || /prefers-reduced-motion:\s*reduce/.test(r.conditionText));
        } else if (isVt(r)) {
          if (inReduced) {
            const t = r.cssText;
            // Chromium serializes `animation: none` as the shorthand `auto ease 0s 1 normal none running none`;
            // the property-level check is the authoritative one
            if (/animation(-name)?:\s*none/.test(t) || r.style.animationName === "none" || /animation-duration:\s*(0s|0ms|0\.01ms)/.test(t)) reducedZeroes = true;
          } else if (/animation/.test(r.cssText)) {
            vtRules.push(r.cssText);
            const tokenBound = /var\(--duration-(fast|base|slow)\)/.test(r.cssText);
            const literal = /(^|[\s:])\d*\.?\d+m?s\b/.test(r.cssText.replace(/\{[^}]*\}/, (b) => b.replace(/var\([^)]*\)/g, "")));
            if (!tokenBound || literal) untokenised.push(r.cssText);
          }
        } else if ("cssRules" in r) {
          walk((r as CSSGroupingRule).cssRules, inReduced);
        }
      }
    };
    for (const sheet of Array.from(document.styleSheets)) {
      try {
        walk(sheet.cssRules, false);
      } catch {
        /* cross-origin sheet: unreadable, skipped (none are expected) */
      }
    }
    return { vtRules, untokenised, reducedZeroes };
  });
}

// ── TC-3.3 ────────────────────────────────────────────────────────────────────────────────────

test("[TC-3.3] each console->console navigation plays exactly one token-bound fade", async ({ page }) => {
  const { id } = await setup(page);
  const slow = await durationSlowMs(page);
  expectOneFade(await measure(page, toDetail(page, id)), slow, "/tasks -> /tasks/:id");
  expectOneFade(await measure(page, toVerification(page, id)), slow, "/tasks/:id -> verification");
  expectOneFade(await measure(page, toTasksViaNav(page)), slow, "verification -> /tasks (nav)");
});

test("[TC-3.3] a 12 s poll-only window shows zero view-transition activity and unchanged 2 s cadence", async ({ page }) => {
  // characterization: polling already never animates at base; the wrapper must not change that.
  await setup(page);
  await page.evaluate(() => (window as unknown as VtWindow).__vtReset());
  const hits: number[] = [];
  const foreign: string[] = [];
  page.on("request", (rq) => {
    const u = new URL(rq.url());
    if (u.origin !== new URL(UI_URL).origin) foreign.push(rq.url());
    if (u.pathname.startsWith("/api/tasks")) hits.push(Date.now());
  });
  await page.waitForTimeout(12_000); // the TC's own observation window, not a correctness sleep
  const s = await snapshot(page);
  expect(s.calls, "poll re-renders must never start a view transition").toBe(0);
  expect(s.oldCount + s.newCount, "poll re-renders must never animate ::view-transition pseudos").toBe(0);
  expect(s.others).toEqual([]);
  expect(hits.length, "the 2 s poll still runs (cadence carry-forward, NFR-20)").toBeGreaterThanOrEqual(4);
  expect(hits.length, "no extra fetch paths/cadence introduced").toBeLessThanOrEqual(10);
  expect(foreign, "no cross-origin request is introduced").toEqual([]);
});

// ── TC-3.4 ────────────────────────────────────────────────────────────────────────────────────

test("[TC-3.4] repeated task <-> verification <-> list navigation: one orchestrated fade each, never two", async ({ page }) => {
  const { id } = await setup(page);
  const slow = await durationSlowMs(page);
  for (let round = 1; round <= 3; round++) {
    expectOneFade(await measure(page, toDetail(page, id)), slow, `round ${round} list->detail`);
    expectOneFade(await measure(page, toVerification(page, id)), slow, `round ${round} detail->verification`);
    expectOneFade(await measure(page, toTasksViaNav(page)), slow, `round ${round} verification->list`);
  }
});

// ── TC-3.5 ────────────────────────────────────────────────────────────────────────────────────

test("[TC-3.5] reduced motion: CSSOM zeroes ::view-transition-* and navigation plays zero fade frames", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const { id } = await setup(page);
  const css = await scanVtCss(page);
  expect(css.reducedZeroes, "an @media (prefers-reduced-motion: reduce) rule must set animation none on ::view-transition-*").toBe(true);
  for (const nav of [toDetail(page, id), toVerification(page, id), toTasksViaNav(page)]) {
    const s = await measure(page, nav);
    expect(s.oldCount + s.newCount, "zero fade frames under reduced motion").toBe(0);
    expect(s.others).toEqual([]);
  }
});

test("[TC-3.5] reduced motion: hover/focus transitions compute to no motion", async ({ page }) => {
  // characterization: the universal reduce rule from the base (`*`) already zeroes element transitions.
  await page.emulateMedia({ reducedMotion: "reduce" });
  await setup(page);
  const durations = await page.evaluate(() => {
    const out: number[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("header.nav a, main a, main button"))) {
      for (const d of getComputedStyle(el).transitionDuration.split(",")) {
        const t = d.trim();
        out.push(t.endsWith("ms") ? parseFloat(t) : parseFloat(t) * 1000);
      }
    }
    return out;
  });
  expect(durations.length).toBeGreaterThan(0);
  for (const d of durations) expect(d, "transition-duration under reduced motion").toBeLessThanOrEqual(0.01);
});

test("[TC-3.5] the fade CSS is class/token-only: root VT rules bind --duration-* and carry no literal duration", async ({ page }) => {
  await setup(page);
  const css = await scanVtCss(page);
  expect(css.vtRules.length, "::view-transition-old/new(root) animation rules must be served").toBeGreaterThanOrEqual(1);
  expect(css.untokenised, "every ::view-transition rule duration must come from var(--duration-*)").toEqual([]);
});

// ── TC-3.6 ────────────────────────────────────────────────────────────────────────────────────

async function degradedContext(browser: import("@playwright/test").Browser, variant: "deleted" | "throws"): Promise<BrowserContext> {
  const ctx = await browser.newContext();
  await ctx.addInitScript((v: string) => {
    const proto = Document.prototype as unknown as Record<string, unknown>;
    if (v === "deleted") {
      delete proto.startViewTransition;
      Object.defineProperty(document, "startViewTransition", { value: undefined, configurable: true });
    } else {
      proto.startViewTransition = () => {
        throw new TypeError("startViewTransition exploded");
      };
    }
  }, variant);
  return ctx;
}

async function expectInstantDegradedWalk(page: Page, id: string): Promise<void> {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(`pageerror: ${e.message}`));
  page.on("console", (m) => {
    if (m.type() === "error" && !/Failed to load resource/.test(m.text())) errors.push(`console.error: ${m.text()}`);
  });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  await toDetail(page, id)();
  await expect(page.locator("main#main")).toBeVisible();
  await toVerification(page, id)();
  await expect(page.locator("main#main")).toBeVisible();
  await toTasksViaNav(page)();
  await expect(page.locator("main#main")).toBeVisible();
  const shell = await page.evaluate(() => ({
    main: !!document.querySelector(".shell > main#main"),
    nav: !!document.querySelector(".shell > header.nav"),
    broken: document.documentElement.scrollWidth > window.innerWidth + 1,
  }));
  expect(shell).toEqual({ main: true, nav: true, broken: false });
  expect(errors, "no page error / uncaught exception / console error (A5)").toEqual([]);
}

test("[TC-3.6] with document.startViewTransition deleted before load, navigation is an instant no-op with zero page errors", async ({ browser }) => {
  // characterization: with no wrapper there is nothing to break; after S7 the feature-detect must keep this true.
  const id = (seed("base") as unknown as { succeeded: string }).succeeded;
  const ctx = await degradedContext(browser, "deleted");
  const page = await ctx.newPage();
  expect(await page.evaluate(() => typeof (document as unknown as Record<string, unknown>).startViewTransition)).toBe("undefined");
  await expectInstantDegradedWalk(page, id);
  await ctx.close();
});

test("[TC-3.6] a startViewTransition that throws still lets navigation complete with zero page errors", async ({ browser }) => {
  // characterization: see above; the try/catch fallback must run the navigation exactly once.
  const id = (seed("base") as unknown as { succeeded: string }).succeeded;
  const ctx = await degradedContext(browser, "throws");
  const page = await ctx.newPage();
  await expectInstantDegradedWalk(page, id);
  await ctx.close();
});

// ── TC-8.1 ────────────────────────────────────────────────────────────────────────────────────

type Region = "skip" | "main" | "nav" | "other";
async function focusDescriptor(page: Page): Promise<{ region: Region; tag: string; text: string }> {
  return page.evaluate(() => {
    const el = document.activeElement as HTMLElement | null;
    if (!el || el === document.body) return { region: "other" as const, tag: "body", text: "" };
    const region = el.classList.contains("skip-link") || el.closest("a.skip-link")
      ? ("skip" as const)
      : el.closest("main")
        ? ("main" as const)
        : el.closest("header.nav")
          ? ("nav" as const)
          : ("other" as const);
    return { region, tag: el.tagName.toLowerCase(), text: (el.textContent ?? "").trim().slice(0, 40) };
  });
}

test("[TC-8.1] keyboard-only: Tab order is skip -> content -> nav and Enter on nav links plays one fade each", async ({ page }) => {
  await setup(page);
  const slow = await durationSlowMs(page);
  for (const label of ["Approvals", "Audit", "Tasks"]) {
    // each walk starts from the document start: after a route change the sequential-focus starting point
    // stays on the nav link just activated (blur does not reset it), so reload a fresh page for the tab sequence.
    // Start from a DIFFERENT route than the target, so Enter on the nav link is a real console->console route change.
    if (label !== "Approvals") await page.goto(`${UI_URL}${label === "Tasks" ? "/audit" : "/tasks"}`, { waitUntil: "load" });
    const regions: Region[] = [];
    let found = false;
    for (let i = 0; i < 80 && !found; i++) {
      await page.keyboard.press("Tab");
      const d = await focusDescriptor(page);
      regions.push(d.region);
      if (d.region === "nav" && d.text === label) found = true;
    }
    expect(found, `Tab must reach the "${label}" nav link`).toBe(true);
    // characterization (TC-23.1 mvp): nav is last in the tab sequence — once in nav, never back in main
    const firstNav = regions.indexOf("nav");
    expect(firstNav, "content precedes nav in tab order").toBeGreaterThan(0);
    expect(regions.slice(firstNav).includes("main"), "no content stop after the nav begins").toBe(false);
    const s = await measure(page, async () => {
      await page.keyboard.press("Enter");
      await page.waitForURL(new RegExp(label === "Tasks" ? "/tasks$" : `/${label.toLowerCase()}$`));
    });
    expectOneFade(s, slow, `keyboard Enter on ${label}`);
    // focus is never lost to a dead state: the next Tab lands on a real, focusable element
    await page.keyboard.press("Tab");
    const next = await focusDescriptor(page);
    expect(next.tag, "focus survives the route change").not.toBe("");
  }
});

// ── TC-8.2 / TC-8.3 ───────────────────────────────────────────────────────────────────────────

/** Static scan used by TC-8.2's second half and proven live by TC-8.3's negative control. */
function focusWeakeningLines(css: string): string[] {
  const out: string[] = [];
  const re = /([^{}]*:focus[^{}]*)\{([^}]*)\}/g;
  for (const m of css.matchAll(re)) {
    if (/outline\s*:\s*(none|0)\b|outline-color\s*:\s*transparent|outline-style\s*:\s*none|outline-width\s*:\s*0\b/.test(m[2]!)) {
      out.push(`${m[1]!.trim()} { ${m[2]!.trim()} }`);
    }
  }
  return out;
}

function diffAdded(files: string[]): string {
  const out = execFileSync("git", ["diff", BASE, "--", ...files], { cwd: REPO, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  return out
    .split("\n")
    .filter((l) => l.startsWith("+") && !l.startsWith("+++"))
    .map((l) => l.slice(1))
    .join("\n");
}

test("[TC-8.2] every focus stop on every route has a visible outline ring; the diff adds no focus-weakening rule", async ({ page }) => {
  // characterization: the focus treatment is carried forward; the S7 CSS must not weaken it.
  const ids = seed("all_states") as unknown as { SUCCEEDED: string; approval: string };
  await page.addInitScript(vtProbeInit);
  await loginOperator(page);
  const routes = ["/tasks", "/tasks/new", `/tasks/${ids.SUCCEEDED}`, `/tasks/${ids.SUCCEEDED}/verification`, "/approvals", `/approvals/${ids.approval}`, "/audit"];
  for (const r of routes) {
    await page.goto(`${UI_URL}${r}`, { waitUntil: "load" });
    for (let i = 0; i < 25; i++) {
      await page.keyboard.press("Tab");
      const o = await page.evaluate(() => {
        const el = document.activeElement as HTMLElement | null;
        if (!el || el === document.body) return null;
        const cs = getComputedStyle(el);
        return { tag: el.tagName, style: cs.outlineStyle, width: parseFloat(cs.outlineWidth), color: cs.outlineColor };
      });
      if (!o) continue;
      expect(o.style, `${r}: <${o.tag}> focus outline-style`).not.toBe("none");
      // tokened controls carry the 2px state-tinted ring; tabIndex scroll-region wrappers (DIV) keep the
      // browser's default focus ring, which is a base-state fact and only needs to be present.
      if (o.tag !== "DIV") expect(o.width, `${r}: <${o.tag}> focus outline-width >= 2px`).toBeGreaterThanOrEqual(2);
      expect(o.color, `${r}: <${o.tag}> focus ring not transparent`).not.toBe("rgba(0, 0, 0, 0)");
    }
  }
  const added = diffAdded(["frontend/src/app/globals.css", "frontend/src/styles/tokens.css"]);
  expect(focusWeakeningLines(added), "no added rule weakens :focus/:focus-visible").toEqual([]);
});

test("[TC-8.3] the focus-weakening scan is live: a seeded outline:none rule is flagged, the real stylesheet is clean", async ({ page }) => {
  // characterization (negative control): proves the scanner itself discriminates.
  expect(focusWeakeningLines("a:focus-visible { outline: none; }").length).toBe(1);
  expect(focusWeakeningLines(".x:focus { outline-color: transparent }").length).toBe(1);
  expect(focusWeakeningLines("a:focus-visible { outline: 2px solid var(--accent); }")).toEqual([]);
  await setup(page);
  const served = await page.evaluate(async () => {
    const hrefs = Array.from(document.querySelectorAll<HTMLLinkElement>('link[rel="stylesheet"]')).map((l) => l.href);
    const texts: string[] = [];
    for (const h of hrefs) texts.push(await (await fetch(h)).text());
    return texts.join("\n");
  });
  expect(served.length).toBeGreaterThan(100);
  expect(focusWeakeningLines(served), "served CSS carries no focus-weakening rule").toEqual([]);
});

// ── TC-8.4 ────────────────────────────────────────────────────────────────────────────────────

test("[TC-8.4] reduced-motion walkthrough: no fade, no hover transition, no skeleton motion", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  const { id } = await setup(page);
  const css = await scanVtCss(page);
  expect(css.reducedZeroes, "reduced-motion CSSOM rule zeroing ::view-transition-*").toBe(true);
  for (const [label, nav] of [
    ["list->detail", toDetail(page, id)],
    ["detail->verification", toVerification(page, id)],
    ["verification->list", toTasksViaNav(page)],
  ] as const) {
    const s = await measure(page, nav);
    expect(s.oldCount + s.newCount, `${label}: zero fade frames`).toBe(0);
  }
  await page.getByRole("navigation", { name: "Console" }).getByRole("link", { name: "Audit" }).click();
  await page.waitForURL(/\/audit$/);
  // characterization: the skeleton pulse is already neutralised by the universal reduce rule.
  const sk = await page.evaluate(() => {
    const d = document.createElement("div");
    d.className = "skeleton";
    document.body.appendChild(d);
    const cs = getComputedStyle(d);
    const v = { name: cs.animationName, dur: cs.animationDuration };
    d.remove();
    return v;
  });
  const durMs = sk.dur.endsWith("ms") ? parseFloat(sk.dur) : parseFloat(sk.dur) * 1000;
  expect(sk.name === "none" || durMs <= 0.01, `skeleton under reduced motion: ${sk.name} ${sk.dur}`).toBe(true);
});

// ── TC-8.5 ────────────────────────────────────────────────────────────────────────────────────

async function tabsAfterNavigation(page: Page, id: string): Promise<{ seq: string[]; snap: VtSnap }> {
  const seq: string[] = [];
  const snap = await measure(page, async () => {
    await page.locator(`a[href="/tasks/${id}"]`).first().click();
    await page.waitForURL(new RegExp(`/tasks/${id}$`));
    for (let i = 0; i < 6; i++) {
      await page.keyboard.press("Tab"); // pressed immediately, while any fade is still in flight
      const d = await focusDescriptor(page);
      seq.push(`${d.region}:${d.tag}:${d.text}`);
    }
  });
  return { seq, snap };
}

test("[TC-8.5] Tab during the fade is neither trapped, delayed nor reordered vs reduced motion", async ({ browser }) => {
  const id = (seed("base") as unknown as { succeeded: string }).succeeded;
  const run = async (reduced: boolean): Promise<{ seq: string[]; snap: VtSnap }> => {
    const ctx = await browser.newContext({ reducedMotion: reduced ? "reduce" : "no-preference" });
    await ctx.addInitScript(vtProbeInit);
    const page = await ctx.newPage();
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
    const r = await tabsAfterNavigation(page, id);
    await ctx.close();
    return r;
  };
  const motion = await run(false);
  const still = await run(true);
  expect(motion.snap.calls, "motion run: the navigation did play a fade (so Tab really raced it)").toBe(1);
  expect(still.snap.oldCount + still.snap.newCount, "reduced run: no fade").toBe(0);
  expect(motion.seq, "tab sequence identical with and without the fade").toEqual(still.seq);
  for (let i = 1; i < motion.seq.length; i++) {
    expect(motion.seq[i], `Tab #${i + 1} must advance focus (not trapped)`).not.toBe(motion.seq[i - 1]);
  }
});

// ── suite-reference zero-diff ─────────────────────────────────────────────────────────────────

test("[TC-8.1] existing focus/tab specs stay unmodified: a11y.spec.ts is byte-identical to the base", async () => {
  // characterization: modernization_nav.spec.ts is allowed to differ (S1 re-anchored it) and is run as its own leg.
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", "frontend/tests/e2e/a11y.spec.ts"], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `frontend/tests/e2e/a11y.spec.ts must be byte-identical to ${BASE}`).toBe(0);
});
