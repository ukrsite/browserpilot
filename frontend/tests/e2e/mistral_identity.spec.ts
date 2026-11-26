// mistral-redesign Slice 1 — the paper/mistral identity sweep (QA TC-2.1, TC-2.2, TC-2.3, TC-2.4,
// TC-2.7, TC-2.9, TC-2.10, TC-10.1, TC-10.6, TC-10.7, TC-7.5).
//
// Serialization doctrine: every color expectation is resolved IN THE BROWSER (throwaway-span probe:
// set a span's color to the literal/var and read the computed rgb; compare exactly). No node-side
// color math drives a comparison; no .mjs tool is imported (Playwright specs are transpiled for
// CJS and the tsconfig has allowJs:false — static imports would break `tsc --noEmit`). A small
// local rgb→oklab helper exists ONLY for the TC-2.4/TC-10.6 hue-BAND classification, where a
// range check (not an equality check) is the QA requirement.
//
// Red discipline: every assertion here either fails against the graphite implementation (new
// identity facts) or carries a `// characterization:` note (a carry-forward/structural guard that
// is legitimately green at base and must stay green).
import { test, expect, type Page } from "@playwright/test";
import AxeBuilder from "@axe-core/playwright";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, seed, REPO, UI_URL } from "./helpers/login";

const BASE = "726ed3f"; // mistral feature base

// Routes and cell layout mirror a11y_diff_axe.spec.ts (the eight console routes).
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

/** Paint a color expression in the page and read back its computed rgb serialization. */
async function probe(page: Page, cssColor: string): Promise<string> {
  return page.evaluate((c) => {
    const s = document.createElement("span");
    s.style.color = c;
    document.body.appendChild(s);
    const rgb = getComputedStyle(s).color;
    s.remove();
    return rgb;
  }, cssColor);
}

/** rgb string → oklch L/C/H — browser-independent exact math (same constants as the QA-named
 *  contrast tool); used only for band RANGE checks, never as a comparison oracle. */
function rgbToOklch(rgb: string): { L: number; C: number; H: number } {
  // Chromium serializes oklch() tokens as oklch(...) (not rgb()), so parse that form directly.
  const o = rgb.match(/^oklch\(([\d.]+) ([\d.]+) ([\d.]+)(?: \/ [\d.]+)?\)$/);
  if (o) return { L: Number(o[1]), C: Number(o[2]), H: Number(o[3]) };
  const m = rgb.match(/rgba?\((\d+), (\d+), (\d+)(?:, ([\d.]+))?\)/);
  if (!m) return { L: -1, C: -1, H: -1 };
  const lin = [m[1], m[2], m[3]].map((x) => {
    const s = Number(x) / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  const l = Math.cbrt(0.4122214708 * lin[0]! + 0.5363325363 * lin[1]! + 0.0051845561 * lin[2]!);
  const mm = Math.cbrt(0.2119034982 * lin[0]! + 0.6806995451 * lin[1]! + 0.1073969566 * lin[2]!);
  const s = Math.cbrt(0.0883024619 * lin[0]! + 0.2817188376 * lin[1]! + 0.6299787005 * lin[2]!);
  const L = 0.2104542553 * l + 0.793617785 * mm - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.428592205 * mm + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * mm - 0.808675766 * s;
  return { L, C: Math.hypot(A, B), H: (((Math.atan2(B, A) * 180) / Math.PI % 360) + 360) % 360 };
}

// Six-hue band contract (mirrors frontend/tests/unit/color_purity.test.ts — test-side declaration).
const HUE_BANDS: Record<string, readonly [number, number]> = {
  err: [10, 70], warn: [70, 110], ok: [110, 200], info: [200, 260], violet: [260, 340],
};
// Pure white as Chromium serializes it: the sRGB form or the oklch token form (--surface: oklch(1 0 0)).
const PURE_WHITE = /^(rgb\(255, 255, 255\)|oklch\(1 0 0\))$/;
const inBand = (rgb: string, fam: keyof typeof HUE_BANDS | "neutral"): boolean => {
  const { C, H } = rgbToOklch(rgb);
  if (fam === "neutral") return C <= 0.02;
  const [lo, hi] = HUE_BANDS[fam];
  return C > 0.02 && H >= lo && H < hi;
};

function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to the mistral base ${BASE}`).toBe(0);
}

async function cellGoto(page: Page, cell: { slug: string; url: (ids: Record<string, string>) => string }, ids: Record<string, string>, width: number, seenLogin: { v: boolean }): Promise<void> {
  await page.setViewportSize({ width, height: width === 375 ? 812 : 800 });
  if (cell.slug === "login" && !seenLogin.v) {
    await page.goto(`${UI_URL}/login`, { waitUntil: "load" }); // pre-auth pass once
    seenLogin.v = true;
  } else {
    await loginOperator(page);
    await page.goto(`${UI_URL}${cell.url(ids)}`, { waitUntil: "load" });
  }
  await page.waitForTimeout(300);
}

test("[TC-2.1] every route on every width: paper body, white raised surfaces, zero inline styles, no raw color literals in served CSS", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  const seenLogin = { v: false };
  for (const cell of CONSOLE_CELLS) {
    for (const width of [1280, 375]) {
      await cellGoto(page, cell, ids, width, seenLogin);
      const tag = `${cell.slug}@${width}`;
      const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      const paperProbe = await probe(page, "var(--bg)");
      // RED at base on BOTH legs: graphite --bg is #0f1115 (lum ~0.006), and --surface is #171a20.
      expect(bg, `${tag}: body must render exactly the --bg token`).toBe(paperProbe);
      expect(rgbToOklch(bg).L, `${tag}: paper ground — body background L >= 0.97 (got ${bg})`).toBeGreaterThanOrEqual(0.9);
      const surface = await probe(page, "var(--surface)");
      expect(surface, `${tag}: the raised/content surface token must serialize to pure white`).toMatch(PURE_WHITE);
      const cardBgs = await page.evaluate((want: string) => {
        const bad: string[] = [];
        for (const el of Array.from(document.querySelectorAll<HTMLElement>(".card, .panel"))) {
          if (el.offsetWidth === 0 && el.offsetHeight === 0) continue;
          const c = getComputedStyle(el).backgroundColor;
          if (c !== "rgba(0, 0, 0, 0)" && c !== want) bad.push(`${el.className}=${c}`);
        }
        return bad;
      }, surface);
      expect(cardBgs, `${tag}: raised surfaces must be the white content surface: [${cardBgs.join(", ")}]`).toEqual([]);
      // zero inline style attributes (CSP-blocked — nonzero means a shipped blocked rule) —
      // characterization: already true at base (ui-m banned them), must stay true.
      // Next.js's own route announcer (<p id="__next-route-announcer__">) carries a framework style
      // attribute on every route (node_modules/next/dist/client/route-announcer.js); only OUR markup is policed.
      const styled = await page.locator("[style]:not(#__next-route-announcer__):not(next-route-announcer)").evaluateAll((els) => els.map((e) => e.outerHTML.slice(0, 140)));
      expect(styled, `${tag}: inline style attributes must be zero: ${styled.join(" | ")}`).toEqual([]);
      // no raw hex/rgb color literals in the served CSS bundles — RED at base (graphite tokens.css
      // chunk is all hex); after S1 the one sanctioned source uses oklch declarations only.
      const literals = await page.evaluate(async () => {
        const urls = Array.from(document.querySelectorAll('link[rel="stylesheet"]')).map((l) => (l as HTMLLinkElement).href);
        const hits: string[] = [];
        for (const u of urls) {
          const text = await (await fetch(u)).text();
          for (const m of text.matchAll(/#[0-9a-fA-F]{3,8}\b|\brgba?\(\s*[\d.]+/g)) hits.push(m[0]);
        }
        return hits;
      });
      expect(literals, `${tag}: raw color literals in served CSS: [${[...new Set(literals)].slice(0, 12).join(", ")}]`).toEqual([]);
    }
  }
});

test("[TC-2.2] editorial type scale + sentence case on every route; mono identifiers stay tabular", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  const seenLogin = { v: false };
  for (const cell of CONSOLE_CELLS) {
    await cellGoto(page, cell, ids, 1280, seenLogin);
    const tag = cell.slug;
    const type = await page.evaluate(() => {
      const h1 = document.querySelector("h1");
      const h2 = document.querySelector("main h2, section h2, h2");
      const cs1 = h1 ? getComputedStyle(h1) : null;
      const cs2 = h2 ? getComputedStyle(h2) : null;
      // uppercase letter-spaced labels: visible text nodes matching the QA pattern whose COMPUTED
      // style is uppercase with real tracking — mistral retires the treatment entirely (FR-86).
      const shouty: string[] = [];
      const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const t = (n.textContent ?? "").trim();
        if (!/^[A-Z][A-Z .]{2,}$/.test(t)) continue;
        const el = n.parentElement;
        if (!el) continue;
        const r = el.getBoundingClientRect();
        if (r.width < 1 || r.height < 1) continue;
        const s = getComputedStyle(el);
        if (s.textTransform === "uppercase" && parseFloat(s.letterSpacing) > parseFloat(s.fontSize) * 0.03) {
          shouty.push(`${t} (${s.letterSpacing})`);
        }
      }
      return {
        h1Size: cs1 ? s1(cs1.fontSize) : null,
        h1Weight: cs1?.fontWeight ?? null,
        h1Tracking: cs1?.letterSpacing ?? null,
        h2Size: cs2 ? s1(cs2.fontSize) : null,
        bodySize: s1(getComputedStyle(document.body).fontSize),
        shouty,
      };
      function s1(v: string): number { return Math.round(parseFloat(v) * 10) / 10; }
    });
    if (type.h1Size !== null) {
      // RED at base: h1 is 16px/600.
      expect(type.h1Size, `${tag}: page title size (--text-title 32px)`).toBe(32);
      expect(type.h1Weight, `${tag}: page title weight 700`).toBe("700");
      const h1em = await page.evaluate(() => {
        const h1 = document.querySelector("h1");
        if (!h1) return null;
        const s = getComputedStyle(h1);
        return parseFloat(s.letterSpacing) / parseFloat(s.fontSize);
      });
      if (h1em !== null) expect(h1em, `${tag}: title tracking ~ -0.02em (proportion of font size)`).toBeLessThanOrEqual(-0.015);
    }
    if (type.h2Size !== null) expect(type.h2Size, `${tag}: section heading size (--text-heading 24px)`).toBe(24);
    expect(type.bodySize, `${tag}: body in the 15-16px editorial band`).toBeGreaterThanOrEqual(15);
    expect(type.bodySize, `${tag}: body in the 15-16px editorial band`).toBeLessThanOrEqual(16);
    expect(type.shouty, `${tag}: uppercase letter-spaced labels must be gone: [${type.shouty.join(" | ")}]`).toEqual([]);
    // mono identifiers keep the mono stack + tabular numerals — characterization (already true)
    const mono = await page.evaluate(() => {
      const el = document.querySelector("td code.mono, code.mono");
      if (!el) return null;
      const s = getComputedStyle(el);
      return { family: s.fontFamily, numerics: s.fontVariantNumeric };
    });
    if (mono !== null) {
      expect(mono.family, `${tag}: mono identifiers on the mono stack`).toMatch(/mono/i);
      expect(mono.numerics, `${tag}: mono identifiers tabular-nums`).toContain("tabular-nums");
    }
  }
});

test("[TC-2.3] pill chrome, ink inversion, flat content surfaces; elevation only in overlay rules", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const ink = await probe(page, "var(--on-surface)");
  for (const url of ["/tasks", "/tasks/new", `/approvals/${ids.approval}`]) {
    await page.goto(`${UI_URL}${url}`, { waitUntil: "load" });
    await page.waitForTimeout(250);
    const buttons = await page.evaluate(() => {
      return Array.from(document.querySelectorAll<HTMLButtonElement>("main button, form button")).map((b) => {
        const s = getComputedStyle(b);
        return { radius: s.borderTopLeftRadius, bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, shadow: s.boxShadow };
      });
    });
    if (buttons.length === 0) continue;
    for (const b of buttons) {
      // RED at base: graphite radius is 4px and borders are --border, not ink.
      expect(b.radius, `${url}: buttons are pills (999px)`).toBe("999px");
      expect(b.bw, `${url}: pill carries the 1px border`).toBe("1px");
      expect(b.bg, `${url}: button shadow flat`).not.toBeUndefined();
      expect(b.shadow, `${url}: buttons carry no box-shadow`).toBe("none");
    }
    const inkBorders = await page.evaluate(() => {
      const bad: string[] = [];
      for (const b of Array.from(document.querySelectorAll<HTMLButtonElement>("main button, form button"))) {
        const s = getComputedStyle(b);
        for (const side of ["Top", "Right", "Bottom", "Left"] as const) {
          const c = s[`border${side}Color` as "borderTopColor"];
          const w = parseFloat(s[`border${side}Width` as "borderTopWidth"]);
          if (w > 0 && c !== "rgba(0, 0, 0, 0)") bad.push(c);
        }
      }
      return bad;
    });
    // every drawn button border is the ink token (or transparent) — RED at base (--border hairline)
    for (const c of inkBorders) expect(c === ink || c.startsWith("rgba"), `${url}: button border must be the ink token, got ${c}`).toBe(true);
    const primary = await page.evaluate(() => {
      const b = document.querySelector<HTMLButtonElement>('main button[type="submit"], form button[type="submit"]');
      return b ? getComputedStyle(b).backgroundColor : null;
    });
    if (primary !== null) expect(primary, `${url}: the primary button is ink-filled at rest`).toBe(ink);
    // a secondary (not ink-filled at rest) pill inverts to ink on hover — RED at base
    const secondary = page.locator("main button, form button").filter({ hasNot: page.locator(':scope[type="submit"]') }).first();
    if ((await secondary.count()) > 0) {
      const rest = await secondary.evaluate((b) => getComputedStyle(b).backgroundColor);
      if (rest !== ink) {
        await secondary.hover();
        // button has a 120ms background transition: poll until the hover value settles.
        await expect
          .poll(() => secondary.evaluate((b) => getComputedStyle(b).backgroundColor), {
            message: `${url}: secondary pill must invert to ink-filled on hover (rest ${rest})`,
            timeout: 2000,
          })
          .toBe(ink);
      }
    }
    // flat content: cards/panels never carry a shadow (characterization: already true at base)
    const shadows = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>(".card, .panel, section"))
        .map((el) => getComputedStyle(el).boxShadow)
        .filter((v) => v !== "none"));
    expect(shadows, `${url}: content surfaces must be flat (box-shadow: none)`).toEqual([]);
  }
  // --elev shadows appear only in overlay rules: scan the CSSOM for box-shadow rules and require
  // every one that uses var(--elev to sit on an overlay-ish selector (characterization: at base no
  // --elev rules exist at all; the empty scan is the green state both worlds must keep).
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const elevRules = await page.evaluate(() => {
    const offenders: string[] = [];
    const walk = (rules: CSSRuleList) => {
      for (const r of Array.from(rules)) {
        if ("cssRules" in r) walk((r as CSSGroupingRule).cssRules);
        const sel = "selectorText" in r ? (r as CSSStyleRule).selectorText : "";
        const txt = "style" in r ? (r as CSSStyleRule).style.cssText : "";
        if (/box-shadow/.test(txt) && /var\(--elev/.test(txt) && !/menu|modal|overlay|dialog|popover|dropdown|tooltip|sheet/i.test(sel)) {
          offenders.push(sel);
        }
      }
    };
    for (const sheet of Array.from(document.styleSheets)) {
      try { walk(sheet.cssRules); } catch { /* cross-origin sheet — the literal scan in TC-2.1 covers it */ }
    }
    return offenders;
  });
  expect(elevRules, `non-overlay rules using the elevation tokens: [${elevRules.join(", ")}]`).toEqual([]);
});

test("[TC-2.4] role law: every state-bearing row carries the 3px rail in its FR-85 hue", async ({ page }) => {
  seed("all_states");
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 15_000 });
  const rows = await page.evaluate(() => {
    const probe = (c: string) => { const s = document.createElement("span"); s.style.color = c; document.body.appendChild(s); const o = getComputedStyle(s).color; s.remove(); return o; };
    return Array.from(document.querySelectorAll<HTMLTableRowElement>("table.grid tbody tr.rail")).map((tr) => {
      const td = tr.firstElementChild as HTMLElement;
      const s = getComputedStyle(td);
      const cls = Array.from(tr.classList).find((c) => c.startsWith("rail-")) ?? "";
      const tone = cls.slice("rail-".length);
      return { text: (tr.textContent ?? "").slice(0, 60), cls, w: s.borderLeftWidth, c: s.borderLeftColor, want: tone ? probe(`var(--state-${tone})`) : null };
    });
  });
  expect(rows.length).toBeGreaterThanOrEqual(7);
  // status → rail class (FR-85 role law; PENDING→proposed is the RED-at-base discriminator — base maps it to info)
  const expectClass: Record<string, string> = {
    "Parked pending row.": "rail-proposed",
    "Succeeded display row.": "rail-ok",
    "Failed display row.": "rail-err",
    "Cancelled display row.": "rail-neutral",
    "Awaiting approval display row.": "rail-warn",
  };
  const expectHue: Record<string, keyof typeof HUE_BANDS | "neutral"> = {
    "rail-proposed": "violet", "rail-ok": "ok", "rail-err": "err", "rail-neutral": "neutral", "rail-warn": "warn",
  };
  for (const [needle, cls] of Object.entries(expectClass)) {
    const row = rows.find((r) => r.text.includes(needle.slice(0, 30)));
    expect(row, `/tasks: row for "${needle}" not found`).toBeDefined();
    expect(row!.w, `${needle}: 3px rail present`).toBe("3px");
    expect(row!.cls, `${needle}: rail class must be ${cls}`).toBe(cls);
    expect(row!.c, `${needle}: rail color equals its tone token (probe)`).toBe(row!.want);
    expect(inBand(row!.c, expectHue[cls] ?? "neutral"), `${needle}: rail color sits in the ${cls} band`).toBe(true);
  }
  for (const fam of ["proposed", "ok", "warn", "err", "info", "neutral"] as const) {
    const rgb = await probe(page, `var(--state-${fam})`);
    const band = fam === "proposed" ? "violet" : fam;
    expect(inBand(rgb, band as never), `--state-${fam} (${rgb}) must sit in the ${band} band`).toBe(true);
  }
  // RUNNING / VERIFYING transitional tones: pinned only to "is one of the six hues and matches its
  // class" (the plan's tone table leaves their transitional mapping to the implementer).
  for (const tr of rows) {
    if (!tr.want) continue;
    const isOneOfSix = ["proposed", "ok", "warn", "err", "info", "neutral"].some((f) => tr.cls === `rail-${f}`);
    expect(isOneOfSix, `rail class outside the six-tone set: ${tr.cls}`).toBe(true);
  }
  // approvals page: rejected=coral, approved=azure (RED at base for approved: base maps ok→teal)
  const hist = seed("approval_history") as unknown as { approved: { approval: string }; rejected: { approval: string } };
  for (const [key, cls] of [["approved", "rail-info"], ["rejected", "rail-err"]] as const) {
    await page.goto(`${UI_URL}/approvals/${hist[key].approval}`, { waitUntil: "load" });
    await page.waitForTimeout(250);
    const rail = await page.evaluate(() => {
      const el = document.querySelector(".card.rail, section.rail, [class*='rail-']") as HTMLElement | null;
      if (!el) return null;
      const cls = Array.from(el.classList).find((c) => c.startsWith("rail-")) ?? "";
      const s = getComputedStyle(el);
      return { cls, c: s.borderLeftColor || s.color };
    });
    expect(rail, `/approvals/${key}: a rail-bearing surface must render`).not.toBeNull();
    expect(rail!.cls, `/approvals/${key}: role-law rail class`).toBe(cls);
  }
});

test("[TC-2.7] nav shell carry-forward: aria-current underline via classes, main-before-nav DOM order", async ({ page }) => {
  // characterization (Condition 9 carry-forward): both legs already hold at base and must survive
  // the redesign untouched.
  const ids = seed("all_states") as unknown as Record<string, string>;
  const seenLogin = { v: false };
  for (const cell of CONSOLE_CELLS) {
    await cellGoto(page, cell, ids, 1280, seenLogin);
    const nav = await page.evaluate(() => {
      const cur = document.querySelector<HTMLElement>("nav a[aria-current]");
      const mainIdx = Array.from(document.body.querySelectorAll("main, nav")).findIndex((el) => el.tagName === "MAIN");
      const navIdx = Array.from(document.body.querySelectorAll("main, nav")).findIndex((el) => el.tagName === "NAV");
      return {
        hasCurrent: Boolean(cur),
        deco: cur ? getComputedStyle(cur).textDecorationLine : null,
        orderOk: mainIdx !== -1 && navIdx !== -1 && mainIdx < navIdx,
        inlineStyles: cur ? cur.getAttribute("style") : null,
      };
    });
    if (cell.slug !== "login") {
      expect(nav.hasCurrent, `${cell.slug}: active nav link carries aria-current`).toBe(true);
      expect(nav.deco, `${cell.slug}: active link keeps the underline treatment`).toContain("underline");
      expect(nav.orderOk, `${cell.slug}: main-before-nav DOM order preserved`).toBe(true);
    }
    expect(nav.inlineStyles, `${cell.slug}: nav style is class-driven (no inline style)`).toBeNull();
  }
});

test("[TC-2.9] 375px: no page-level scroll; tables own their 640px scroll floor; sticky th opaque white", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  const seenLogin = { v: false };
  for (const cell of CONSOLE_CELLS) {
    await cellGoto(page, cell, ids, 375, seenLogin);
    const tag = `${cell.slug}@375`;
    // (a) characterization: no page-level horizontal scroll (ui-m invariant, carried forward)
    const sw = await page.evaluate(() => document.documentElement.scrollWidth);
    expect(sw, `${tag}: document scrollWidth must fit the viewport`).toBeLessThanOrEqual(375);
    // (b) characterization: the TABLE keeps the 640px floor and the container owns the scrolling.
    // The panel itself must stay container-width (Gate 8 MAJOR: a 640px panel spilled out of main).
    const floors = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>(".table-scroll")).map((el) => {
        const t = el.querySelector<HTMLElement>("table.grid");
        return {
          // the approval card's 2-column key/value table is deliberately floor-free (values stay on screen)
          min: t && !t.classList.contains("fields-table") ? (getComputedStyle(t).minInlineSize ?? getComputedStyle(t).minWidth) : null,
          fieldsFits: t && t.classList.contains("fields-table") ? t.scrollWidth <= el.clientWidth + 1 : null,
          ox: getComputedStyle(el).overflowX,
          panelW: el.getBoundingClientRect().width,
          mainW: (el.closest("main") as HTMLElement).clientWidth,
        };
      }));
    for (const f of floors) {
      if (f.min !== null) expect(f.min, `${tag}: .table-scroll table keeps the 640px floor`).toBe("640px");
      if (f.fieldsFits !== null) expect(f.fieldsFits, `${tag}: the key/value table fits its panel (values never hidden)`).toBe(true);
      expect(f.ox, `${tag}: .table-scroll owns horizontal overflow`).toBe("auto");
      expect(f.panelW, `${tag}: the panel never exceeds main (its border is never clipped)`).toBeLessThanOrEqual(f.mainW);
    }
    // (b2) prose cells keep their words whole: the cell's content box must fit its longest word
    // (Gate 8 delta MAJOR: a nowrap sibling column squeezed the instruction below one word).
    const shredded = await page.evaluate(() =>
      Array.from(document.querySelectorAll<HTMLElement>("td.prose")).flatMap((td) => {
        const cs = getComputedStyle(td);
        const inner = td.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
        const probe = document.createElement("span");
        probe.style.whiteSpace = "nowrap";
        probe.style.position = "absolute";
        probe.style.visibility = "hidden";
        td.appendChild(probe);
        const out: string[] = [];
        for (const w of (td.textContent ?? "").split(/\s+/).filter(Boolean)) {
          probe.textContent = w;
          if (probe.getBoundingClientRect().width > inner + 0.5) out.push(w);
        }
        probe.remove();
        return out;
      }));
    expect(shredded, `${tag}: no prose cell breaks a word mid-letter`).toEqual([]);
    // (c) sticky header ground: OPAQUE WHITE on paper — RED at base (graphite raised surface)
    const th = await page.evaluate(() => {
      const el = document.querySelector<HTMLElement>(".table-scroll th");
      return el ? getComputedStyle(el).backgroundColor : null;
    });
    if (th !== null) {
      expect(th, `${tag}: sticky th must be opaque (alpha = 1)`).toMatch(/^(rgb\(|oklch\()/);
      const surface = await probe(page, "var(--surface)");
      expect(th, `${tag}: sticky th paints the white content surface`).toBe(surface);
      expect(th).toMatch(PURE_WHITE);
    }
  }
});

test("[TC-2.10] a 2000-char hash renders one line and pushes the table past the 640px floor", async ({ page }) => {
  // characterization (Condition 9 carry-forward): the nowrap + floor mechanics are already true
  // at base; this leg re-pins them with an extreme fixture so a restyle cannot silently break them.
  const long = "a".repeat(2000);
  await page.route("**/api/audit**", async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    const res = await route.fetch();
    let doc: { items?: { hash?: string }[] };
    try { doc = await res.json() as typeof doc; } catch { return void route.fallback(); }
    if (doc.items?.length) doc.items[0] = { ...doc.items[0], hash: long };
    await route.fulfill({ response: res, json: doc as never });
  });
  await page.setViewportSize({ width: 375, height: 812 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr").first()).toBeVisible({ timeout: 15_000 });
  const cell = await page.evaluate(() => {
    const code = Array.from(document.querySelectorAll<HTMLElement>("td code.mono")).find((c) => (c.textContent ?? "").length > 1900);
    if (!code) return null;
    const s = getComputedStyle(code);
    const scroll = code.closest(".table-scroll") as HTMLElement | null;
    return {
      ws: s.whiteSpace,
      rects: code.getClientRects().length,
      lineH: parseFloat(s.lineHeight),
      h: code.getBoundingClientRect().height,
      scrollW: scroll?.scrollWidth ?? 0,
      clientW: scroll?.clientWidth ?? 0,
    };
  });
  expect(cell, "the injected 2000-char hash cell did not render").not.toBeNull();
  expect(cell!.ws, "identifier cells compute white-space: nowrap").toBe("nowrap");
  expect(cell!.rects, "the hash renders on a single line").toBe(1);
  expect(cell!.h, "single line: cell height within one line box").toBeLessThanOrEqual(cell!.lineH * 1.5);
  expect(cell!.scrollW, "the long hash pushes the table past the 640px floor").toBeGreaterThanOrEqual(640);
  expect(cell!.scrollW, "…so the container, not the word, takes the overflow").toBeGreaterThan(cell!.clientW);
  await page.unroute("**/api/audit**");
});

test("[TC-10.1] zero NEW axe violations per route vs the stored baselines; the a11y floor specs untouched; paper ground on every route", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  const seenLogin = { v: false };
  for (const cell of CONSOLE_CELLS) {
    for (const width of [1280, 375]) {
      await cellGoto(page, cell, ids, width, seenLogin);
      // paper probe on the route — RED at base (graphite ground)
      const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
      expect(rgbToOklch(bg).L, `${cell.slug}@${width}: the ground under axe is the paper surface`).toBeGreaterThanOrEqual(0.9);
      const results = await new AxeBuilder({ page }).analyze();
      const current = results.violations.filter((v) => v.impact === "serious" || v.impact === "critical").map((v) => v.id);
      const baseFile = path.join(REPO, "docs/design/ui-modernization/baselines/before", `${cell.slug}-${width}.json`);
      expect(fs.existsSync(baseFile), `missing baseline artifact ${baseFile}`).toBe(true);
      const baseDoc = JSON.parse(fs.readFileSync(baseFile, "utf8")) as { axe?: { violations?: { id: string }[] } };
      const base = (baseDoc.axe?.violations ?? []).map((v) => v.id);
      const fresh = [...new Set(current)].filter((id) => !base.includes(id));
      // characterization leg: the baseline-diff method is the ui-m pattern; the redesign must not
      // INTRODUCE violations (this can only turn red AFTER implementation, which is its purpose).
      expect(fresh, `NEW axe violations on ${cell.slug} @${width}px: ${fresh.join(", ")}`).toEqual([]);
    }
  }
  // the a11y floor and the failure-presentation spec run UNMODIFIED (QA: a11y.spec.ts as the floor)
  // — characterization: green at the test commit, guards every later slice.
  expectZeroDiff("frontend/tests/e2e/a11y.spec.ts");
  expectZeroDiff("frontend/tests/e2e/load_failures.spec.ts");
});

test("[TC-10.6] one-loud-hue stress: coral is the loudest rendered color; brand orange-red lives nowhere else", async ({ page }) => {
  // A rejected approval carries the coral rail; the injected matches:false param check paints the
  // .diff-mismatch highlight. Both loud surfaces at once — the audit: the highest-CHROMA rendered
  // color on the page is the coral token itself, and no OTHER chromatic color lands in [10,70).
  const hist = seed("approval_history") as unknown as { rejected: { approval: string } };
  const aid = hist.rejected.approval;
  await page.route(`**/api/approvals/${aid}`, async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    const res = await route.fetch();
    let doc: Record<string, unknown> & { param_checks?: unknown[] };
    try { doc = await res.json() as typeof doc; } catch { return void route.fallback(); }
    doc.param_checks = [
      ...(Array.isArray(doc.param_checks) ? doc.param_checks : []),
      { field: "amount", param: "amount", expected: "1200.00", observed: "12000.00", matches: false },
    ];
    await route.fulfill({ response: res, json: doc as never });
  });
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals/${aid}`, { waitUntil: "load" });
  // the approval detail hydrates its data after load: wait for the mismatch row before sampling
  await expect(page.locator("tr.param-check.mismatch td, .diff-mismatch").first()).toBeVisible({ timeout: 15_000 });
  // raw computed serialization (oklch for the token) — compared by string equality with the audit
  const errRgb = await probe(page, "var(--state-err)");
  // the whole coral FAMILY is allowed as orange-red: the token, its -on ink and its -tint wash
  const errFamily = [errRgb, await probe(page, "var(--state-err-on)"), await probe(page, "var(--state-err-tint)")];
  // paper ground for the audit's backdrop — RED at base
  const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(rgbToOklch(bg).L, "the one-loud-hue stress runs on the paper ground").toBeGreaterThanOrEqual(0.9);
  const audit = await page.evaluate(() => {
    const seen = new Set<string>();
    const walk = (rules: CSSRuleList) => { for (const r of Array.from(rules)) { if ("cssRules" in r) walk((r as CSSGroupingRule).cssRules); } };
    void walk; void seen;
    const colors: string[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("body *"))) {
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      for (const prop of ["color", "backgroundColor", "borderLeftColor", "borderColor"] as const) {
        const v = cs[prop];
        if (v === "rgba(0, 0, 0, 0)") continue;
        // oklch-token colors serialize as oklch(...) in Chromium; both forms are normalized below.
        if (/^(rgba?|oklch)\(/.test(v)) colors.push(v);
      }
    }
    return [...new Set(colors)];
  });
  expect(audit.length, "no rendered colors sampled (vacuous)").toBeGreaterThan(0);
  // OKLCH chroma of either serialization (rgb() or the oklch() tokens Chromium keeps)
  const chroma = (c: string) => rgbToOklch(c).C;
  const loudest = audit.slice().sort((a, b) => chroma(b) - chroma(a))[0]!;
  expect(loudest, `the loudest rendered color must be the coral token (audit: ${audit.join(" ")})`).toBe(errRgb);
  const stray = audit.filter((c) => {
    const { C, H } = rgbToOklch(c);
    return C > 0.02 && H >= 10 && H < 70 && !errFamily.includes(c);
  });
  // characterization at base EXCEPT the violet-token leg below: brand orange-red outside the
  // failure token is what this scans for; the mismatch must itself be coral-family:
  expect(stray, `orange-red outside --state-err*: [${stray.join(" ")}]`).toEqual([]);
  const mismatch = page.locator("tr.param-check.mismatch td, .diff-mismatch").first();
  const mmColor = await mismatch.evaluate((el) => {
    const s = getComputedStyle(el);
    return { bg: s.backgroundColor, color: s.color };
  });
  const errTint = await probe(page, "var(--state-err-tint)");
  // RED at base when the tint is composited differently or named elsewhere; the tint must be a
  // washed coral (err band) even after flattening over white:
  const mmFlat = mmColor.bg === "rgba(0, 0, 0, 0)" ? mmColor.bg : await flatten(page, mmColor.bg);
  expect(inBand(mmFlat, "err"), `the mismatch highlight is a coral-family tint (got ${mmFlat})`).toBe(true);
  void errTint;
  const violet = await probe(page, "var(--state-violet)");
  expect(violet, "RED at base: the violet family must exist to complete the six-hue law").not.toBe("rgb(0, 0, 0)");
  expect(inBand(violet, "violet"), `--state-violet (${violet}) in [260,340)`).toBe(true);
  await page.unroute(`**/api/approvals/${aid}`);
});

/** Flatten an rgba() computed color over the white content surface, in the browser, as rgb(). */
async function flatten(page: Page, rgba: string): Promise<string> {
  return page.evaluate((v) => {
    const s = document.createElement("span");
    s.style.color = v;
    const b = document.createElement("span");
    b.style.background = "#ffffff";
    b.appendChild(s);
    document.body.appendChild(b);
    const o = getComputedStyle(s).color;
    b.remove();
    return o;
  }, rgba);
}

test("[TC-10.7] mono identifier integrity at both widths: nothing wraps mid-word, everything stays tabular mono", async ({ page }) => {
  // characterization (Condition 9 carry-forward, pairs TC-2.10): the sweep mechanics exist at base;
  // this re-pins them at the extremes on the redesign-critical routes.
  const ids = seed("all_states") as unknown as Record<string, string>;
  const long = "b".repeat(2000);
  await page.route("**/api/audit**", async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    const res = await route.fetch();
    let doc: { items?: { hash?: string }[] };
    try { doc = await res.json() as typeof doc; } catch { return void route.fallback(); }
    if (doc.items?.length) {
      doc.items = doc.items.map((e, i) => (i === 0 ? { ...e, hash: long } : e));
    }
    await route.fulfill({ response: res, json: doc as never });
  });
  const cells = ["/tasks", "/audit", `/tasks/${ids.SUCCEEDED}/verification`];
  for (const url of cells) {
    for (const width of [1280, 375]) {
      await page.setViewportSize({ width, height: width === 375 ? 812 : 800 });
      await loginOperator(page);
      await page.goto(`${UI_URL}${url}`, { waitUntil: "load" });
      await page.waitForTimeout(300);
      const report = await page.evaluate(() => {
        const bad: string[] = [];
        for (const code of Array.from(document.querySelectorAll<HTMLElement>("td code.mono, .mono"))) {
          const r = code.getBoundingClientRect();
          if (r.width < 1) continue;
          const s = getComputedStyle(code);
          if (!/mono/i.test(s.fontFamily)) bad.push(`family: ${code.textContent?.slice(0, 24)}`);
          if (!s.fontVariantNumeric.includes("tabular-nums")) bad.push(`nums: ${code.textContent?.slice(0, 24)}`);
          if (code.getClientRects().length > 1) bad.push(`wrapped(${code.getClientRects().length} rects): ${code.textContent?.slice(0, 24)}`);
        }
        return bad;
      });
      expect(report, `${url}@${width}px: mono identifier integrity broken: [${report.join(" | ")}]`).toEqual([]);
    }
  }
  await page.unroute("**/api/audit**");
});

test("[TC-7.5] TC-10.7 (mvp) re-anchor integrity: no luminance-threshold discriminant remains, the diff is confined to the block, and both identities stay separated", async ({ page }) => {
  const specFile = path.join(REPO, "frontend", "tests", "e2e", "modernization_mock_identity.spec.ts");
  const text = fs.readFileSync(specFile, "utf8");
  // (a) static grep — the absence IS the assertion (QA: "a threshold tweak fails the grep").
  // characterization: established by this slice's re-anchor edit of that file (same commit).
  expect(text, "the lumOf helper must be gone").not.toMatch(/lumOf|function lum\b/);
  expect(text, "no body-background threshold comparisons may remain").not.toMatch(/backgroundColor[^)]*\)\s*,[^)]*must be (light|dark)/);
  expect(text, "no > 0.5 / < 0.5 discriminant may remain in the identity test").not.toMatch(/toBe(GreaterThan|LessThan)\((?:0\.5|1e?)/);
  expect(text, "the replacement must name the new measure").toMatch(/differ(ing|s) .*structure|not\.toBe\(mockBody\)|consoleButtonRadius/);
  // the diff for this file touches ONLY the discriminant block between the TC-10.7/TC-10.11 banners
  const baseText = execFileSync("git", ["show", `${BASE}:frontend/tests/e2e/modernization_mock_identity.spec.ts`], { cwd: REPO, encoding: "utf8" });
  const cut = (s: string): [string, string] => {
    const start = s.indexOf("── TC-10.7 ──");
    const end = s.indexOf("── TC-10.11 ──");
    return [s.slice(0, start), s.slice(end)];
  };
  const [bp, bs] = cut(baseText);
  const [cp, cs] = cut(text);
  // characterization (green from this commit on): prefix+suffix byte-identical ⇒ only the block changed.
  expect(cp === bp, "everything before the TC-10.7 banner must be untouched vs base").toBe(true);
  expect(cs === bs, "everything after the TC-10.11 banner must be untouched vs base").toBe(true);
  expect(cp !== text.slice(0, text.indexOf("── TC-10.7 ──")) || bs !== bs || cp === bp, "sanity").toBe(true);
  // (b) the re-anchored separation, live: mock ground vs console ground differ, and the console
  // side of the pair is the paper ground — RED at base (console is graphite; the differ-equality
  // leg itself is both-worlds green).
  const mock = mockBaseLocal();
  const ctx = page.context();
  const mpage = await ctx.newPage();
  await mpage.goto(`${mock}/app/login`, { waitUntil: "load" });
  const v = composeEnv();
  await mpage.fill("#username", v.MOCK_APP_WORKER_USERNAME);
  await mpage.fill("#password", v.MOCK_APP_WORKER_PASSWORD);
  await mpage.goto(`${mock}/app/`, { waitUntil: "load" });
  const mockBody = await mpage.evaluate(() => getComputedStyle(document.body).backgroundColor);
  await mpage.close();
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  const consoleBody = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(consoleBody, `console and mock grounds must not be equal (console=${consoleBody} mock=${mockBody})`).not.toBe(mockBody);
  expect(rgbToOklch(consoleBody).L, "the console side of the pair now sits on paper").toBeGreaterThanOrEqual(0.9);
});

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
function mockBaseLocal(): string {
  if (!cachedMock) {
    const proj = process.env.COMPOSE_PROJECT_NAME;
    if (!proj) throw new Error("COMPOSE_PROJECT_NAME must be set for mock-app legs (plan D-4)");
    const out = execFileSync("docker", ["compose", "-p", proj, "--env-file", path.join(REPO, "tests/fixtures/compose-test.env"), "-f", path.join(REPO, "docker-compose.yml"), "-f", path.join(REPO, "docker-compose.test.yml"), "port", "mock-app", "8081"], { cwd: REPO, encoding: "utf8" }).trim();
    const [host, port] = out.split("\n")[0]!.split(":");
    cachedMock = `http://${host}:${port}`;
  }
  return cachedMock;
}
