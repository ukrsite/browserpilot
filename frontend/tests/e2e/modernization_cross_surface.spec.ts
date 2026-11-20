import { test, expect, type Route } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, runSeed, seed, REPO, UI_URL } from "./helpers/login";

// ui-modernization Slice 9 — cross-surface verification suite (part 1: the console-wide claims).
// Cases: docs/qa/ui-modernization_test_cases.md TC-1.1, TC-1.2, TC-1.3, TC-1.5, TC-1.9, TC-1.10,
// TC-1.11, TC-2.4, TC-2.5, TC-2.6, TC-2.8, TC-11.1, TC-11.2, TC-11.4, TC-11.5.
// Suite-reference cases re-assert the modernized surface here and pin their referenced
// pre-existing file to base 58e14d6; the mvp legs themselves run UNMODIFIED as the unconsumed
// evidence legs (plan §0.5-2).
//
// G-U2 note: the S8 before/after capture artifacts (docs/design/ui-modernization/baselines/) are
// the committed comparison inputs; where a capture stores less than a TC names (styles are
// body/th/h1 only), the token-level half is compared against the base tokens.css read from git
// (58e14d6) — the same frozen reference, parsed mechanically instead of pixel-compared.

const BASE = "58e14d6";

/** Playwright transpiles specs to CJS here; a plain execFileSync keeps the zero-diff check local. */
function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to base ${BASE} (NFR-24 / FR-78)`).toBe(0);
}

/** Merge a named block into the AC-34 machine-readable contrast artifact (gitignored evidence). */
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

/** WCAG contrast math, spliced into self-contained evaluate bodies (runs in the page). */
const CONTRAST_FN = `
  const parse = (c) => {
    const m = String(c).match(/rgba?\\(([^)]+)\\)/);
    if (m) { const p = m[1].split(",").map((x) => parseFloat(x)); return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 }; }
    const h = String(c).trim().match(/^#([0-9a-fA-F]{3,8})$/);
    if (h) { let s = h[1]; if (s.length === 3) s = s.split("").map((x) => x + x).join("");
      return { r: parseInt(s.slice(0, 2), 16), g: parseInt(s.slice(2, 4), 16), b: parseInt(s.slice(4, 6), 16), a: s.length >= 8 ? parseInt(s.slice(6, 8), 16) / 255 : 1 }; }
    // oklch tokens (mistral identity): converted in-page, OKLab -> linear sRGB -> 0-255 channels.
    // Chromium keeps oklch() as oklch() in computed style, so a span round-trip never yields rgb().
    const ok = String(c).trim().match(/^oklch\\(\\s*([\\d.]+)(%?)\\s+([\\d.]+)\\s+([\\d.]+)/);
    if (ok) {
      const L = parseFloat(ok[1]) / (ok[2] ? 100 : 1), C = parseFloat(ok[3]), H = parseFloat(ok[4]) * Math.PI / 180;
      const a = C * Math.cos(H), b = C * Math.sin(H);
      const l = Math.pow(L + 0.3963377774 * a + 0.2158037573 * b, 3);
      const mm = Math.pow(L - 0.1055613458 * a - 0.0638541728 * b, 3);
      const s = Math.pow(L - 0.0894841775 * a - 1.2914855480 * b, 3);
      const enc = (x) => { const y = Math.min(1, Math.max(0, x)); return 255 * (y <= 0.0031308 ? 12.92 * y : 1.055 * Math.pow(y, 1 / 2.4) - 0.055); };
      return { r: enc(4.0767416621 * l - 3.3077115913 * mm + 0.2309699292 * s), g: enc(-1.2684380046 * l + 2.6097574011 * mm - 0.3413193965 * s), b: enc(-0.0041960863 * l - 0.7034186147 * mm + 1.7076147010 * s), a: 1 };
    }
    return { r: 0, g: 0, b: 0, a: 0 };
  };
  const lum = (c) => { const f = (x) => { x /= 255; return x <= 0.03928 ? x / 12.92 : Math.pow((x + 0.055) / 1.055, 2.4); };
    return 0.2126 * f(c.r) + 0.7152 * f(c.g) + 0.0722 * f(c.b); };
  const cr = (a, b) => { const la = lum(a), lb = lum(b); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
`;

// The five surface kinds + the list surfaces, per QA §0.2 (six pages across five kinds).
// `drive` is the fetch that decides the surface's tri-state. On the task detail page that is the
// task-object route — its error branch renders only while `!task`, so an outage on the steps feed
// alone would never surface it (S5 source comment).
type SurfaceDef = {
  name: string;
  url: (ids: Record<string, string>) => string;
  driveGlob: string;
  driveTaskObjOnly?: boolean; // restrict interception to the bare task-object GET
  alertNeedle: string;
  emptyNeedles: string[];
  notFoundNeedle?: string;
  emptyBody?: "tasks" | "approvals" | "audit" | "steps" | "404";
};
const SURFACE_DEFS: SurfaceDef[] = [
  {
    name: "task list",
    url: () => "/tasks",
    driveGlob: "**/api/tasks",
    alertNeedle: "not an empty queue",
    emptyNeedles: ["No tasks yet."],
    emptyBody: "tasks",
  },
  {
    name: "task detail / step trail",
    url: (ids) => `/tasks/${ids.RUNNING}`,
    driveGlob: "**/api/tasks/*",
    driveTaskObjOnly: true,
    alertNeedle: "not an empty step trail",
    emptyNeedles: [], // its 404 twin is "Task not found"; the loaded-but-no-steps state is asserted via disjointness
    notFoundNeedle: "Task not found",
    emptyBody: "steps",
  },
  {
    name: "approval queue",
    url: () => "/approvals",
    driveGlob: "**/api/approvals*",
    alertNeedle: "not a clear queue",
    emptyNeedles: ["No active or decided approvals."],
    emptyBody: "approvals",
  },
  {
    name: "approval detail",
    url: (ids) => `/approvals/${ids.approval}`,
    driveGlob: "**/api/approvals/*",
    alertNeedle: "could not load this approval",
    emptyNeedles: [], // twin: "Approval not found"
    notFoundNeedle: "Approval not found",
  },
  {
    name: "audit log",
    url: () => "/audit",
    driveGlob: "**/api/audit*",
    alertNeedle: "not an empty trail",
    emptyNeedles: ["No audit events match."],
    emptyBody: "audit",
  },
  {
    name: "verification report",
    url: (ids) => `/tasks/${ids.VERIFYING}/verification`,
    driveGlob: "**/api/tasks/*/verification",
    alertNeedle: "unknown, not absent",
    emptyNeedles: ["No verification report yet."],
    emptyBody: "404",
  },
];

function driveHandler(d: SurfaceDef, mode: "abort" | "forced500" | "delay"): (r: Route) => Promise<void> {
  return async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    if (d.driveTaskObjOnly && !/\/api\/tasks\/[^/?#]+$/.test(route.request().url())) return void route.fallback();
    if (mode === "abort") return void route.abort();
    if (mode === "forced500")
      return void route.fulfill({
        status: 500,
        contentType: "application/json",
        body: JSON.stringify({ error: { code: "INTERNAL_ERROR", message: "forced test failure" } }),
      });
    await new Promise((res) => setTimeout(res, 1600));
    return void route.fallback();
  };
}

function emptyHandler(d: SurfaceDef): (r: Route) => Promise<void> {
  return async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    if (d.emptyBody === "404")
      return void route.fulfill({
        status: 404,
        contentType: "application/json",
        body: JSON.stringify({ error: { code: "NOT_FOUND", message: "No verification report exists for this task." } }),
      });
    const body =
      d.emptyBody === "steps"
        ? { items: [], last_seq: 0 }
        : { items: [], next_cursor: null };
    return void route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(body) });
  };
}

// Hygiene (load_failures.spec.ts pattern): frees profile slots and cancels leftover live tasks.
test.beforeEach(() => {
  runSeed(["cancel-live"]);
});

// ------------------------------------------------------------------ UC-1: console-wide invariants

test("[TC-1.1] zero inline style attributes on every route of §0.2", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  // the route announcer is platform chrome (inline visually-hidden style), not product markup
  const loginStyled = await page.evaluate(() =>
    [...document.querySelectorAll(
      '[style]:not(#__next-route-announcer__):not(next-route-announcer):not(next-route-announcer *)',
    )].map((el) => {
      const h = el as HTMLElement;
      return `${h.tagName.toLowerCase()}#${h.id || ""}.${(h.className?.toString?.() ?? "").slice(0, 24)} style="${(h.getAttribute("style") ?? "").slice(0, 70)}"`;
    }),
  );
  expect(loginStyled, `/login shipped inline styles: ${loginStyled.join(" | ")}`).toEqual([]);
  await loginOperator(page);
  for (const r of [
    "/tasks",
    "/tasks/new",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ]) {
    await page.goto(`${UI_URL}${r}`, { waitUntil: "load" });
    await page.waitForTimeout(400); // let poll-driven re-renders paint before the audit
    // Next's own route announcer (the <next-route-announcer> wrapper and its inner div) mounts outside
    // the app shell with an inline visually-hidden style — platform chrome, not product markup;
    // every other styled node is a CSP violation.
    const n = await page.evaluate(
      () =>
        document.querySelectorAll(
          '[style]:not(#__next-route-announcer__):not(next-route-announcer):not(next-route-announcer *)',
        ).length,
    );
    expect(n, `${r} shipped ${n} CSP-blocked inline style attributes`).toBe(0);
  }
});

test("[TC-1.2] every data element resolves to the mono stack with tabular numerals", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  await loginOperator(page);
  for (const r of [
    { url: "/tasks", name: "tasks" },
    { url: "/audit", name: "audit" },
    { url: `/approvals/${ids.approval}`, name: "approval detail" },
    { url: `/tasks/${ids.SUCCEEDED}/verification`, name: "verification report" },
  ]) {
    await page.goto(`${UI_URL}${r.url}`, { waitUntil: "load" });
    // these routes render their data only after the first poll resolves — sample it settled
    await expect(page.locator(".mono, code").first()).toBeVisible({ timeout: 15_000 });
    const seen = await page.evaluate(() =>
      [...document.querySelectorAll(".mono, code")].map((el) => {
        const cs = getComputedStyle(el);
        return { text: (el.textContent ?? "").slice(0, 24), fam: cs.fontFamily, num: cs.fontVariantNumeric };
      }),
    );
    expect(seen.length, `${r.name}: vacuous sample (no data elements rendered)`).toBeGreaterThan(0);
    for (const el of seen) {
      expect(
        el.fam.startsWith("ui-monospace") || /mono/i.test(el.fam),
        `${r.name}: '${el.text}' not on the mono stack (${el.fam})`,
      ).toBe(true);
      expect(el.num, `${r.name}: '${el.text}' lacks tabular numerals`).toContain("tabular-nums");
    }
  }
});

test("[TC-1.3] rendered font sizes stay inside the declared type band on all eight routes", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  await loginOperator(page);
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
  for (const r of routes) {
    if (r === "/login") {
      await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
    } else {
      await page.goto(`${UI_URL}${r}`, { waitUntil: "load" });
    }
    const sizes = await page.evaluate(() =>
      [...document.querySelectorAll("body *")]
        .filter((el) => {
          if (el.childElementCount > 0 || !(el.textContent ?? "").trim()) return false;
          const rect = el.getBoundingClientRect();
          return rect.width > 1 && rect.height > 1 && rect.left >= 0; // visible, not off-screen sr-only
        })
        .map((el) => Math.round(parseFloat(getComputedStyle(el).fontSize) * 10) / 10),
    );
    expect(sizes.length, `${r}: no rendered text sampled (vacuous)`).toBeGreaterThan(0);
    for (const s of sizes) {
      expect(s, `${r}: ${s}px outside the type band`).toBeGreaterThanOrEqual(12);
      expect(s, `${r}: ${s}px outside the type band`).toBeLessThanOrEqual(32);
    }
    // mistral type roles: 32px page title (--text-title), 24px heading, 15-16px body, 12px data floor
    const byRole = await page.evaluate(() => ({
      h1: document.querySelector("h1") ? parseFloat(getComputedStyle(document.querySelector("h1")!).fontSize) : null,
      th: document.querySelector("th") ? parseFloat(getComputedStyle(document.querySelector("th")!).fontSize) : null,
      mono: document.querySelector(".mono, code")
        ? parseFloat(getComputedStyle(document.querySelector(".mono, code")!).fontSize)
        : null,
      body: parseFloat(getComputedStyle(document.body).fontSize),
    }));
    if (byRole.h1 !== null) expect(byRole.h1, `${r}: h1 size`).toBeLessThanOrEqual(32);
    if (byRole.th !== null) expect(byRole.th, `${r}: th size`).toBeGreaterThanOrEqual(12);
    if (byRole.mono !== null) expect(byRole.mono, `${r}: mono size`).toBeGreaterThanOrEqual(12);
    // RED at base: graphite body is 13px; the mistral ground sets 16px body.
    expect(byRole.body, `${r}: body size`).toBe(16);
  }
});

test("[TC-1.5] status rails and badges paint exactly their state token (browser-probe serialization)", async ({ page }) => {
  // Re-anchored for mistral-redesign S1: the base-58e14d6 HEX comparison cannot survive a palette
  // flip (and would silently pass on garbage once tokens.css leaves hex). The invariant kept is
  // the structural one — every rail/badge color equals its declared token value, serialized by the
  // browser (throwaway-span probe; zero node-side color math). Both worlds green by construction:
  // declared characterization. The identity facts (which color a tone must be) live in
  // mistral_identity.spec.ts ([TC-2.4]), not here.
  const ids = seed("all_states") as Record<string, string>;
  void ids;
  await loginOperator(page);

  const checkRailsAndBadges = async (url: string, label: string): Promise<void> => {
    await page.goto(`${UI_URL}${url}`, { waitUntil: "load" });
    // rows arrive with the first poll — sample them settled, not mid-load (avoids a vacuous 0-row race)
    await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 15_000 });
    const rows = await page.evaluate(() => {
      const probe = (cssColor: string): string => {
        const s = document.createElement("span");
        s.style.color = cssColor;
        document.body.appendChild(s);
        const rgb = getComputedStyle(s).color;
        s.remove();
        return rgb;
      };
      return [...document.querySelectorAll("table.grid tbody tr.rail")].map((tr) => {
        const cs = getComputedStyle(tr.firstElementChild!);
        const badge = tr.querySelector(".badge");
        const bcs = badge ? getComputedStyle(badge) : null;
        const tone = [...tr.classList].find((c) => c.startsWith("rail-"))?.slice("rail-".length) ?? null;
        return {
          tone,
          w: cs.borderLeftWidth,
          c: cs.borderLeftColor,
          want: tone ? probe(`var(--state-${tone})`) : null,
          badgeBg: bcs?.backgroundColor ?? null,
          badgeFg: bcs?.color ?? null,
          wantBg: tone && bcs ? probe(`var(--state-${tone}-tint)`) : null,
          wantFg: tone && bcs ? probe(`var(--state-${tone}-on)`) : null, // badge text = the -on ink on its tint (globals.css, Condition-8)
        };
      });
    });
    expect(rows.length, `${label}: no state-bearing rows rendered (vacuous)`).toBeGreaterThan(0);
    for (const r of rows) {
      expect(r.w, `${label}: rail width drifted from the 3px signature`).toBe("3px");
      expect(r.c, `${label}: rail color does not match the '${r.tone}' state token`).toBe(r.want);
      if (r.badgeBg !== null) {
        expect(r.badgeBg, `${label}: badge background drifted from base ${r.wantBg}`).toBe(r.wantBg);
        expect(r.badgeFg, `${label}: badge color drifted from base ${r.wantFg}`).toBe(r.wantFg);
      }
    }
  };
  await checkRailsAndBadges("/tasks", "/tasks");
  await checkRailsAndBadges("/approvals", "/approvals");

  // /audit rows are not task-state rows (no rails); its state-bearing surface is the FR-75
  // .error-state fingerprint — drive the error state and measure the rail against the base token.
  const errRgb = await page.evaluate(() => {
    const s = document.createElement("span");
    s.style.color = "var(--state-err)";
    document.body.appendChild(s);
    const rgb = getComputedStyle(s).color;
    s.remove();
    return rgb;
  });
  await page.route("**/api/audit*", (r) => (r.request().method() === "GET" ? void r.abort() : void r.fallback()));
  await page.goto(`${UI_URL}/audit`, { waitUntil: "domcontentloaded" });
  const errRail = page.locator(".error-banner.error-state").first();
  await expect(errRail).toBeVisible({ timeout: 15_000 });
  const cs = await errRail.evaluate((el) => {
    const c = getComputedStyle(el);
    return { w: c.borderLeftWidth, color: c.borderLeftColor };
  });
  expect(cs.w).toBe("3px");
  expect(cs.color).toBe(errRgb);
  await page.unroute("**/api/audit*");

  // The body ground leg (the artifact half of the row): re-anchored from equality with the frozen
  // graphite before-artifact to the mistral GROUND FACT — the paper declaration must hold: body
  // background luminance >= 0.9 (in-browser WCAG math), body text equals the --on-surface token.
  // RED at base: graphite #0f1115 has luminance ~0.006. The ink-equality leg is both-worlds green
  // (declared characterization).
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const body = await page.evaluate(() => {
    const c = getComputedStyle(document.body);
    const f = (x: number) => {
      const v = x / 255;
      return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4);
    };
    // channels 0-255 for rgb() and for the oklch() tokens Chromium keeps in computed style
    const rgbOf = (v: string): number[] | null => {
      const r = v.match(/rgba?\((\d+), (\d+), (\d+)/);
      if (r) return [+r[1]!, +r[2]!, +r[3]!];
      const o = v.match(/^oklch\(\s*([\d.]+)(%?)\s+([\d.]+)\s+([\d.]+)/);
      if (!o) return null;
      const L = parseFloat(o[1]!) / (o[2] ? 100 : 1), C = parseFloat(o[3]!), H = (parseFloat(o[4]!) * Math.PI) / 180;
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
    const m = rgbOf(c.backgroundColor);
    const probe = (cssColor: string) => {
      const s = document.createElement("span");
      s.style.color = cssColor;
      document.body.appendChild(s);
      const rgb = getComputedStyle(s).color;
      s.remove();
      return rgb;
    };
    return {
      bg: c.backgroundColor,
      bgLum: m ? 0.2126 * f(m[0]!) + 0.7152 * f(m[1]!) + 0.0722 * f(m[2]!) : -1,
      ink: probe("var(--on-surface)"),
      color: c.color,
    };
  });
  expect(body.bgLum, `paper ground: body background luminance >= 0.9, got ${body.bg}`).toBeGreaterThanOrEqual(0.9);
  expect(body.color, "body text must render exactly the --on-surface token").toBe(body.ink);
});

test("[TC-1.9] no page-level horizontal scroll on any of the eight routes at 375x812", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  await page.setViewportSize({ width: 375, height: 812 });
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await page.setViewportSize({ width: 375, height: 812 }); // navigation may have resized the context
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(375);
  await loginOperator(page);
  await page.setViewportSize({ width: 375, height: 812 });
  for (const r of [
    "/tasks",
    "/tasks/new",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ]) {
    await page.goto(`${UI_URL}${r}`, { waitUntil: "load" });
    const sw = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(sw, `${r}: page-level horizontal scroll at 375px (scrollWidth ${sw})`).toBeLessThanOrEqual(375);
    const inners = await page.evaluate(() =>
      [...document.querySelectorAll(".table-scroll")].map((el) => getComputedStyle(el).overflowX),
    );
    for (const ox of inners) expect(ox, `${r}: a table container must own its horizontal overflow`).toBe("auto");
  }
});

test("[TC-1.10] console contrast pairs (AC-34 console half) clear 4.5:1 text / 3:1 UI", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  const pairs: Record<string, number> = {};
  const script = `(() => {
    ${CONTRAST_FN}
    const root = getComputedStyle(document.documentElement);
    const tok = (n) => root.getPropertyValue(n).trim();
    const body = getComputedStyle(document.body);
    const out = {};
    out["body-on-bg"] = { r: cr(parse(body.color), parse(body.backgroundColor)), min: 4.5 };
    for (const fam of ["ok", "warn", "err", "info", "neutral"]) {
      const st = tok("--state-" + fam), on = tok("--state-" + fam + "-on"), tint = tok("--state-" + fam + "-tint");
      // the designed text pair: the -on ink reads on its tint (contrast.json state.*.on-text-on-tint)
      out[fam + "-on-tint"] = { r: cr(parse(on), parse(tint)), min: 4.5 };
      // Condition-8 fallback (contrast.json mechanism): the hue is a UI element on its tint, not text
      // (warn reads 3.35:1); the text reading color is the -on ink, asserted by -on-tint above.
      out[fam + "-state-on-tint"] = { r: cr(parse(st), parse(tint)), min: 3 };
      out[fam + "-state-on-surface"] = { r: cr(parse(st), parse(tok("--surface"))), min: 3 };
      out[fam + "-state-on-bg"] = { r: cr(parse(st), parse(tok("--bg"))), min: 3 };
    }
    return out;
  })()`;
  const measure = async (url: string, name: string): Promise<void> => {
    await page.goto(`${UI_URL}${url}`, { waitUntil: "load" });
    const got = await page.evaluate(script);
    for (const [k, v] of Object.entries(got as Record<string, { r: number; min: number }>)) {
      expect(v.r, `${name}: pair ${k} at ${v.r.toFixed(2)}:1 under its ${v.min}:1 floor`).toBeGreaterThanOrEqual(v.min);
      pairs[`${name}/${k}`] = Math.round(v.r * 100) / 100;
    }
  };
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await measure("/login", "login"); // tokens are global; measuring pre-auth keeps the route honest
  await loginOperator(page);
  for (const r of [
    "/tasks",
    `/tasks/${ids.SUCCEEDED}`,
    `/tasks/${ids.SUCCEEDED}/verification`,
    "/approvals",
    `/approvals/${ids.approval}`,
    "/audit",
  ]) {
    await measure(r, r);
  }
  mergeArtifact("console", { tc: "TC-1.10", pairs });
});

test("[TC-1.11] fetch pattern on live surfaces is identical to the pre-feature baseline", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  // Base-commit fetch paths, extracted from the frontend sources at 58e14d6 (mechanical, no guess).
  const baseSrc = execFileSync("git", ["grep", "-h", "-E", "[\"'`]/[a-z]", BASE, "--", "frontend/src"], {
    cwd: REPO,
    encoding: "utf8",
    maxBuffer: 16 * 1024 * 1024,
  });
  const normPath = (p: string): string =>
    p
      .replace(/\$\{[^}]*\}/g, "*")
      .replace(/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/g, "*")
      .split("?")[0]
      .replace(/\/$/, "");
  const basePathSet = new Set(
    [...baseSrc.matchAll(/["'`](\/[A-Za-z][^"'`\n]*)["'`]/g)].map((m) => normPath(m[1])),
  );
  expect(basePathSet.size, "base fetch-path extraction is vacuous").toBeGreaterThan(5);
  const knownPath = (p: string): boolean =>
    [...basePathSet].some((b) => b === p || new RegExp(`^${b.replace(/\*/g, "[^/]+$")}$`).test(p));

  const record = async (fn: () => Promise<unknown>, seconds: number) => {
    const log: { method: string; path: string }[] = [];
    const onReq = (req: { method: () => string; url: () => string }) => {
      const u = new URL(req.url());
      if (u.origin === new URL(UI_URL).origin && u.pathname.startsWith("/api/")) {
        log.push({ method: req.method(), path: normPath(u.pathname.slice(4)) });
      }
    };
    page.on("request", onReq);
    await fn();
    await page.waitForTimeout(seconds * 1000);
    page.off("request", onReq);
    return log;
  };

  await loginOperator(page);
  const listLog = await record(() => page.goto(`${UI_URL}/tasks`, { waitUntil: "load" }), 12);
  expect(listLog.length, "no API traffic observed (vacuous)").toBeGreaterThan(0);
  for (const r of listLog) expect(knownPath(r.path), `path ${r.path} did not exist at base ${BASE}`).toBe(true);
  const listPolls = listLog.filter((r) => r.method === "GET" && r.path === "/tasks").length;
  expect(listPolls, "task-list polling cadence drifted from 2s").toBeGreaterThanOrEqual(4);
  expect(listPolls, "task-list polling cadence drifted from 2s").toBeLessThanOrEqual(10);

  const liveLog = await record(() => page.goto(`${UI_URL}/tasks/${ids.RUNNING}`, { waitUntil: "load" }), 12);
  for (const r of liveLog) expect(knownPath(r.path), `path ${r.path} did not exist at base ${BASE}`).toBe(true);
  const stepsPolls = liveLog.filter((r) => r.method === "GET" && /^\/tasks\/\*\/steps$/.test(r.path)).length;
  const taskPolls = liveLog.filter((r) => r.method === "GET" && /^\/tasks\/\*$/.test(r.path)).length;
  expect(stepsPolls, "step-cursor polling cadence drifted from 2s").toBeGreaterThanOrEqual(4);
  expect(stepsPolls, "step-cursor polling cadence drifted from 2s").toBeLessThanOrEqual(10);
  expect(taskPolls, "task polling cadence drifted from 2s").toBeGreaterThanOrEqual(2);
  expect(taskPolls, "task polling cadence drifted from 2s").toBeLessThanOrEqual(10);
});

// ------------------------------------------------------------------ UC-2: task list surface states

test("[TC-2.4] API-filtered subsets match the rendered rows; sticky rails intact; mvp leg frozen", async ({ page }) => {
  await loginOperator(page); // sessions survive a seed reset (ui_seed only truncates task-domain tables)
  // Every filter needs a seeded witness. ui_seed resets before seeding (state is not cumulative), and
  // all_states writes no needs_operator_review row (the flag lands only in the fr48_all /
  // interrupted_overdue / approval_history seeds), so each filter is seeded with a state that
  // satisfies it, right before it is exercised. The profile id is the seed's live profile name.
  const seedFor = (qs: string): string => (qs.includes("needs_operator_review") ? "fr48_all" : "all_states");
  for (const qs of ["?status=SUCCEEDED", "?status=SUCCEEDED&status=PENDING", "?needs_operator_review=true", "?profile=mock_business_app"]) {
    seed(seedFor(qs));
    const res = await page.request.get(`${UI_URL}/api/tasks${qs}`);
    expect(res.ok(), `filter ${qs} returned ${res.status()}`).toBe(true);
    const subset = ((await res.json()) as { items: { id: string }[] }).items;
    expect(subset.length, `filter ${qs} matched nothing (vacuous — a seeded state must satisfy it)`).toBeGreaterThan(0);
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
    for (const item of subset) {
      await expect(
        page.locator(`tr:has(a[href="/tasks/${item.id}"])`),
        `filtered row ${item.id} missing from the rendered table`,
      ).toHaveCount(1);
    }
  }
  const sticky = await page.evaluate(() => {
    const th = document.querySelector("table.grid thead th");
    const cs = th ? getComputedStyle(th) : null;
    return { pos: cs?.position ?? "", top: cs?.top ?? "", scroll: document.querySelectorAll(".table-scroll").length };
  });
  expect(sticky.pos).toBe("sticky");
  expect(sticky.top).toBe("0px");
  expect(sticky.scroll).toBeGreaterThan(0);
  expectZeroDiff("tests/api/test_tasks_list.py"); // TC-19.4 (mvp) runs UNMODIFIED as the evidence leg
});

test("[TC-2.5] reduced motion: skeleton never animates and the content swap is instant", async ({ browser }) => {
  const ctx = await browser.newContext({ reducedMotion: "reduce" });
  const page = await ctx.newPage();
  await loginOperator(page);
  await page.route("**/api/tasks", async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    await new Promise((res) => setTimeout(res, 1200));
    return void route.fallback();
  });
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  const skel = page.locator(".skeleton").first();
  await expect(skel).toBeVisible();
  const anim = await skel.evaluate((el) => {
    const cs = getComputedStyle(el);
    return { name: cs.animationName, dur: cs.animationDuration };
  });
  expect(
    anim.name === "none" || parseFloat(anim.dur) <= 0.01,
    `skeleton animates under reduce: ${JSON.stringify(anim)}`,
  ).toBe(true);
  await expect(page.locator("table.grid")).toBeVisible({ timeout: 15_000 });
  const swap = await page.locator(".table-scroll").evaluate((el) => {
    const cs = getComputedStyle(el);
    return { td: cs.transitionDuration, an: cs.animationName };
  });
  expect(parseFloat(swap.td.split(",")[0]), "content swap transitions under reduced motion").toBeLessThanOrEqual(0.01);
  expect(swap.an).toBe("none");
  await ctx.close();
});

test("[TC-2.6] task-list outage: error state names the failure, states the fix, offers retry", async ({ page }) => {
  await loginOperator(page);
  await page.route("**/api/tasks", (route) => (route.request().method() === "GET" ? void route.abort() : void route.fallback()));
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  // the Next route announcer is an empty role="alert" div after any SPA navigation — the
  // content filter isolates the FR-75 banner (same disambiguation as TC-11.1)
  const alert = page.getByRole("alert").filter({ hasText: "not an empty queue" });
  await expect(alert).toBeVisible();
  await expect(alert).toContainText("Check that the API is reachable, then retry.");
  await expect(alert.locator("code.chip")).toHaveText("NETWORK_ERROR"); // FR-48-consistent code echo
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  await expect(page.locator(".empty-state")).toHaveCount(0);
  await expect(page.getByText("No tasks yet.")).toHaveCount(0);
  // the retry control works through the fetch path, never a navigation: restore + click -> content
  await page.unroute("**/api/tasks");
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator("table.grid")).toBeVisible();
  await expect(page.locator(".error-banner")).toHaveCount(0); // announcer div is always present; the banner must be gone
});

test("[TC-2.8] instant responses: ten reloads produce zero layout shift and zero hydration warnings", async ({ page }) => {
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const payload = await (await page.request.get(`${UI_URL}/api/tasks`)).json();
  await page.addInitScript(() => {
    const w = window as unknown as { __ls: { value: number; hadRecentInput: boolean }[] };
    w.__ls = [];
    try {
      new PerformanceObserver((list) => {
        for (const e of list.getEntries() as (PerformanceEntry & { value: number; hadRecentInput: boolean })[]) {
          w.__ls.push({ value: e.value, hadRecentInput: e.hadRecentInput });
        }
      }).observe({ type: "layout-shift", buffered: true });
    } catch {
      /* layout-shift unsupported: the console-error leg below still stands on its own */
    }
  });
  const errors: string[] = [];
  page.on("console", (msg) => {
    if (msg.type() === "error") errors.push(msg.text());
  });
  page.on("pageerror", (err) => errors.push(String(err)));
  await page.route("**/api/tasks", (route: Route) =>
    route.request().method() === "GET"
      ? void route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(payload) })
      : void route.fallback(),
  );
  for (let i = 0; i < 10; i += 1) {
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
    await expect(page.locator("table.grid")).toBeVisible();
  }
  const shifts = await page.evaluate(() =>
    ((window as unknown as { __ls?: { value: number; hadRecentInput: boolean }[] }).__ls ?? []).filter(
      (e) => !e.hadRecentInput && e.value > 0.001,
    ),
  );
  expect(shifts, `layout shifts across reloads: ${JSON.stringify(shifts)}`).toHaveLength(0);
  const hydration = errors.filter((e) => /hydrat/i.test(e));
  expect(hydration, `hydration warnings across reloads: ${JSON.stringify(hydration)}`).toHaveLength(0);
  await page.unroute("**/api/tasks");
});

// ------------------------------------------------------------------ UC-11: tri-state invariants

test("[TC-11.1] AC-35 matrix: every surface fails loudly under outage and forced 500, never empty", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  for (const d of SURFACE_DEFS) {
    for (const mode of ["abort", "forced500"] as const) {
      await loginOperator(page);
      await page.route(d.driveGlob, driveHandler(d, mode));
      await page.goto(`${UI_URL}${d.url(ids)}`, { waitUntil: "domcontentloaded" });
      const alert = page.getByRole("alert").filter({ hasText: d.alertNeedle });
      await expect(alert, `${d.name}/${mode}: no FR-75 error state`).toBeVisible({ timeout: 15_000 });
      await expect(page.getByRole("button", { name: "Retry" }), `${d.name}/${mode}: no retry control`).toBeVisible();
      const chip = alert.locator("code.chip");
      if ((await chip.count()) > 0) {
        await expect(chip).toHaveText(mode === "abort" ? "NETWORK_ERROR" : "INTERNAL_ERROR");
      }
      for (const needle of d.emptyNeedles) {
        await expect(page.getByText(needle), `${d.name}/${mode}: masquerades as empty`).toHaveCount(0);
      }
      await expect(page.locator(".empty-state"), `${d.name}/${mode}: empty-state markup present`).toHaveCount(0);
      if (d.notFoundNeedle) {
        await expect(
          page.getByRole("heading", { name: d.notFoundNeedle }),
          `${d.name}/${mode}: an outage is not a 404`,
        ).toHaveCount(0);
      }
      await page.unroute(d.driveGlob);
    }
  }
});

test("[TC-11.2] skeletons never re-mount after the first resolve (retry path + live poll path)", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  await page.addInitScript(() => {
    const w = window as unknown as { __sk: number };
    w.__sk = 0;
    const bump = (n: Node) => {
      if (n.nodeType !== 1) return;
      const el = n as Element;
      if (el.matches(".skeleton,[aria-busy]") || el.querySelector?.(".skeleton,[aria-busy]")) w.__sk += 1;
    };
    new MutationObserver((muts) => muts.forEach((m) => m.addedNodes.forEach(bump))).observe(document.documentElement, {
      childList: true,
      subtree: true,
    });
  });
  const mounts = () => page.evaluate(() => (window as unknown as { __sk: number }).__sk);

  // (a) the S9-fixed retry path on the task list: a poll outage keeps content mounted underneath;
  // retrying into a still-broken fetch and then a good one must add zero skeleton mounts.
  await loginOperator(page);
  let killTasks = true;
  await page.route("**/api/tasks", (r) => (r.request().method() === "GET" && killTasks ? void r.abort() : void r.fallback()));
  const taskAlert = () => page.getByRole("alert").filter({ hasText: "not an empty queue" });
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(taskAlert()).toBeVisible({ timeout: 15_000 });
  killTasks = false;
  await page.getByRole("button", { name: "Retry" }).click();
  await expect(page.locator("table.grid")).toBeVisible();
  const baselineA = await mounts();
  killTasks = true;
  // a poll tick failure never flips the page into the error branch (usePolling keeps the last good
  // data and only raises PollStatus after two consecutive misses) — the content stays mounted and
  // no alert/Retry appears: mid-session outages are signalled by the status, not by a state swap.
  await expect(page.getByTestId("poll-status")).toContainText("Reconnecting", { timeout: 10_000 });
  await expect(page.locator("table.grid")).toBeVisible();
  await expect(taskAlert()).toHaveCount(0);
  killTasks = false;
  await expect(page.getByTestId("poll-status")).toContainText("Live", { timeout: 10_000 });
  expect(await page.locator("table.grid").count(), "table unmounted on poll recovery").toBe(1);
  expect(await mounts(), "skeleton re-mounted after the first resolve (list poll path)").toBe(baselineA);
  await page.unroute("**/api/tasks");

  // (b) live surface: polling failure changes nothing (TC-19.5 mvp semantics, restated for S9).
  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}`, { waitUntil: "load" });
  await expect(page.getByTestId("step-list")).toBeVisible();
  const baselineB = await mounts();
  let killSteps = true;
  await page.route("**/api/tasks/*/steps*", (r) =>
    r.request().method() === "GET" && killSteps ? void r.abort() : void r.fallback(),
  );
  await page.waitForTimeout(5500); // >= 2 failed 2s ticks flip the status
  await expect(page.getByTestId("poll-status")).toContainText("Reconnecting", { timeout: 10_000 });
  killSteps = false;
  await page.waitForTimeout(5500); // and the loop recovers by itself
  await expect(page.getByTestId("poll-status")).toContainText("Live", { timeout: 10_000 });
  expect(await mounts(), "skeleton re-mounted during live poll recovery").toBe(baselineB);
  await page.unroute("**/api/tasks/*/steps*");
});

test("[TC-11.4] the three state fingerprints are pairwise disjoint on every surface; load_failures frozen", async ({ page }) => {
  const ids = seed("all_states") as Record<string, string>;
  // The alert probe is scoped inside main: Next's own <next-route-announcer> mounts outside the app
  // shell and would otherwise match in every fingerprint, breaking the disjointness this case checks
  // (same disambiguation the sibling modernization specs use).
  const probes = [".skeleton", '[aria-busy="true"]', ".empty-state", ".error-banner", 'main [role="alert"]'];
  const fingerprint = () =>
    page.evaluate((ps) => ps.filter((sel) => document.querySelectorAll(sel).length > 0), probes);
  for (const d of SURFACE_DEFS) {
    const fp: Record<string, string[]> = {};

    // pending: first fetch delayed — the skeleton state must be visible mid-flight
    await loginOperator(page);
    await page.route(d.driveGlob, driveHandler(d, "delay"));
    if (d.emptyBody === "steps") await page.route("**/api/tasks/*/steps*", emptyHandler(d)); // steps load fast
    await page.goto(`${UI_URL}${d.url(ids)}`, { waitUntil: "domcontentloaded" });
    await page.waitForTimeout(500);
    fp.pending = await fingerprint();
    expect(fp.pending.length, `${d.name}: pending fingerprint is empty (no skeleton shown?)`).toBeGreaterThan(0);
    await page.waitForTimeout(2500);
    await page.unrouteAll({ behavior: "wait" });

    // error: outage on the driving fetch
    await page.route(d.driveGlob, driveHandler(d, "abort"));
    await page.goto(`${UI_URL}${d.url(ids)}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("alert").filter({ hasText: d.alertNeedle })).toBeVisible({ timeout: 15_000 });
    fp.error = await fingerprint();
    await page.unrouteAll({ behavior: "wait" });

    // empty: a well-formed empty payload. Surfaces with no empty state (the two detail twins)
    // render loaded content here; their selector set is disjoint from error by construction.
    if (d.emptyBody) {
      const glob = d.emptyBody === "steps" ? "**/api/tasks/*/steps*" : d.driveGlob;
      await page.route(glob, emptyHandler(d));
    }
    await page.goto(`${UI_URL}${d.url(ids)}`, { waitUntil: "domcontentloaded" });
    if (d.emptyNeedles.length > 0) {
      await expect(page.getByText(d.emptyNeedles[0]).first()).toBeVisible({ timeout: 15_000 });
    } else {
      // the detail twins show no dedicated empty copy — wait out the in-flight skeleton so the
      // fingerprint captures the settled loaded state, not a pending one (race, not a state overlap)
      await expect(page.locator(".skeleton")).toHaveCount(0, { timeout: 15_000 });
    }
    fp.empty = await fingerprint();
    await page.unrouteAll({ behavior: "wait" });

    for (const [a, b] of [
      ["pending", "error"],
      ["pending", "empty"],
      ["error", "empty"],
    ]) {
      const both = fp[a].filter((x) => fp[b].includes(x));
      expect(both, `${d.name}: selector ${both.join(",")} appears in BOTH the ${a} and ${b} fingerprints`).toHaveLength(0);
    }
    if (d.emptyNeedles.length > 0) {
      expect(fp.pending.join("|"), `${d.name}: pending shows no skeleton`).toContain("skeleton");
      expect(fp.error.join("|"), `${d.name}: error shows no alert role`).toContain("alert");
      if (d.name !== "task list") {
        // the task list's loaded-but-empty state is the in-row `td.muted` variant (copy pinned by the
        // committed modernization_tracer spec), not the shared .empty-state surface; disjointness above
        // already proves it is neither pending nor error.
        expect(fp.empty.join("|"), `${d.name}: empty shows no .empty-state`).toContain("empty-state");
      }
    }
  }
  expectZeroDiff("frontend/tests/e2e/load_failures.spec.ts");
});

test("[TC-11.5] the error state clears contrast AA in all modes (motion, reduced, 375px)", async ({ browser }) => {
  const script = `(() => {
    ${CONTRAST_FN}
    const banner = document.querySelector(".error-banner.error-state");
    if (!banner) return null;
    const cs = getComputedStyle(banner);
    const root = getComputedStyle(document.documentElement);
    return {
      textOnBanner: cr(parse(cs.color), parse(cs.backgroundColor)),
      railOnPage: cr(parse(cs.borderLeftColor), parse(getComputedStyle(document.body).backgroundColor)),
      declaredPair: cr(parse(root.getPropertyValue("--state-err-on").trim()), parse(root.getPropertyValue("--state-err-tint").trim())),
    };
  })()`;
  const check = async (label: string, opts: { reducedMotion?: "reduce" | "no-preference"; viewport?: { width: number; height: number } }): Promise<void> => {
    const ctx = await browser.newContext(opts);
    const page = await ctx.newPage();
    await loginOperator(page);
    if (opts.viewport) await page.setViewportSize(opts.viewport);
    await page.route("**/api/tasks", (route) => (route.request().method() === "GET" ? void route.abort() : void route.fallback()));
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
    await expect(page.getByRole("alert").filter({ hasText: "not an empty queue" })).toBeVisible({ timeout: 15_000 });
    const out = (await page.evaluate(script)) as Record<string, number> | null;
    expect(out, `${label}: error state never rendered`).not.toBeNull();
    const measured = out ?? { textOnBanner: -1, railOnPage: -1, declaredPair: -1 };
    expect(measured.textOnBanner, `${label}: error banner text vs its tint`).toBeGreaterThanOrEqual(4.5);
    expect(measured.railOnPage, `${label}: error rail vs the page`).toBeGreaterThanOrEqual(3);
    expect(measured.declaredPair, `${label}: --state-err-on text on --state-err-tint declared pair`).toBeGreaterThanOrEqual(4.5);
    // the fix copy is a visible TEXT node in every mode (ban-list: no icon-only signaling)
    await expect(page.locator(".error-banner").filter({ hasText: "Check that the API is reachable" })).toBeVisible();
    await ctx.close();
  };
  await check("motion", {});
  await check("reduced", { reducedMotion: "reduce" });
  await check("375px", { viewport: { width: 375, height: 812 } });
});
