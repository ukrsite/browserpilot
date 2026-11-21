// mistral-redesign Slice 5 — audit log + verification report surfaces at the paper/mistral identity
// (QA TC-5.1 .. TC-5.9, UC-5; UC-3 verification nav target context).
//
// Serialization doctrine (same as mistral_identity / mistral_tasks / mistral_approvals): every color
// expectation is resolved IN THE BROWSER — a throwaway span paints var(--token) and the computed
// serialization is compared as a raw string against the element's computed value.
//
// Red discipline: assertions are either S5 new-identity facts (RED against the pre-S5 markup/CSS) or
// carry a `// characterization:` comment (a carry-forward already true at the slice-4 base).
//
// S5 new-identity contract asserted here (RED pre-S5):
//   (a) the audit event-type filter is a pill control (fully rounded);
//   (b) audit payload VALUES render mono + tabular-nums (keys already do);
//   (c) verification check rows carry the 3px status rail: pass = teal (--state-ok), fail = coral
//       (--state-err), and the failing row's cells are the err-tint mismatch highlight;
//   (d) the pending report panel is a flat bento panel (radius >= 12px, hairline, no shadow);
//   (e) the safety-violation banner wears the 3px coral rail (loudest element, SI-4 invariant).
// VerificationReportView.tsx must stay byte-identical to the base (its tabIndex scroll wrappers are
// frozen) — the rail/tint must therefore come from page-level markup / CSS, never that component.
import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, loginAuditor, runSeed, seed, REPO, UI_URL } from "./helpers/login";

const BASE = "726ed3f"; // mistral feature base (mvp suite-ref specs are byte-identical to it)

test.beforeEach(() => {
  runSeed(["cancel-live"]); // users + free profile slots (same hygiene as load_failures.spec.ts)
});

// ── helpers ───────────────────────────────────────────────────────────────────────────────────

async function probe(page: Page, cssColor: string): Promise<string> {
  return page.evaluate((c) => {
    const s = document.createElement("span");
    s.style.color = c;
    document.body.appendChild(s);
    const v = getComputedStyle(s).color;
    s.remove();
    return v;
  }, cssColor);
}

function chromaOf(c: string): number {
  const o = c.match(/^oklch\(([\d.]+) ([\d.]+) ([\d.]+)(?: \/ [\d.]+)?\)$/);
  if (o) return Number(o[2]);
  const m = c.match(/rgba?\((\d+), (\d+), (\d+)/);
  if (!m) return -1;
  const lin = [m[1], m[2], m[3]].map((x) => {
    const s = Number(x) / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  const l = Math.cbrt(0.4122214708 * lin[0]! + 0.5363325363 * lin[1]! + 0.0051845561 * lin[2]!);
  const mm = Math.cbrt(0.2119034982 * lin[0]! + 0.6806995451 * lin[1]! + 0.1073969566 * lin[2]!);
  const s = Math.cbrt(0.0883024619 * lin[0]! + 0.2817188376 * lin[1]! + 0.6299787005 * lin[2]!);
  const A = 1.9779984951 * l - 2.428592205 * mm + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * mm - 0.808675766 * s;
  return Math.hypot(A, B);
}

/** Alpha channel of a computed color serialization (oklch(.. / a), rgba(.., a), or opaque). */
function alphaOf(c: string): number {
  const o = c.match(/\/\s*([\d.]+%?)\s*\)$/);
  if (o) return o[1]!.endsWith("%") ? parseFloat(o[1]!) / 100 : Number(o[1]);
  const r = c.match(/^rgba\([^,]+,[^,]+,[^,]+,\s*([\d.]+)\)$/);
  if (r) return Number(r[1]);
  return 1;
}

function gitDiffStatus(file: string): number {
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
    return 0;
  } catch (err) {
    return (err as { status?: number }).status ?? -1;
  }
}

function expectZeroDiff(file: string): void {
  expect(gitDiffStatus(file), `${file} must be byte-identical to the mistral base ${BASE} (suite-ref / frozen)`).toBe(0);
}

/** Static markup contract: ids/roles/names/test-ids/aria/href literals and JSX text must be identical
 *  to the base — S5 is class-level only (FR-90), so this multiset may not change. */
function markupContract(src: string): string[] {
  const attrs = [...src.matchAll(/\b(id|role|name|htmlFor|data-testid|aria-[a-z]+|type|href|tabIndex)=("[^"]*"|\{[^}]*\})/g)].map((m) => `${m[1]}=${m[2]}`);
  const texts = [...src.matchAll(/>\s*([^<>{}\n][^<>{}]*?)\s*</g)].map((m) => m[1]!.replace(/\s+/g, " ").trim()).filter((t) => t.length > 0);
  const lits = [...src.matchAll(/"([A-Z][^"\n]{6,})"/g)].map((m) => m[1]!);
  return [...attrs, ...texts, ...lits].sort();
}
function baseSource(rel: string): string {
  return execFileSync("git", ["show", `${BASE}:${rel}`], { cwd: REPO, encoding: "utf8" });
}
function nowSource(rel: string): string {
  return fs.readFileSync(path.join(REPO, rel), "utf8");
}
function expectMarkupContractIntact(rel: string): void {
  expect(markupContract(nowSource(rel)), `${rel}: ids/roles/accessible names/text must be unchanged vs ${BASE} (class-level only)`).toEqual(
    markupContract(baseSource(rel)),
  );
}

/** Every drawn color (text, background, borders) of the visible elements under a selector root. */
async function drawnColors(page: Page, root = "main"): Promise<string[]> {
  return page.evaluate((sel) => {
    const out = new Set<string>();
    const host = document.querySelector(sel);
    if (!host) return [];
    for (const el of [host, ...Array.from(host.querySelectorAll<HTMLElement>("*"))] as HTMLElement[]) {
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      const cs = getComputedStyle(el);
      if (cs.display === "none" || cs.visibility === "hidden") continue;
      const vals = [cs.color, cs.backgroundColor];
      for (const side of ["Top", "Right", "Bottom", "Left"] as const) {
        if (parseFloat(cs[`border${side}Width` as "borderTopWidth"]) > 0) vals.push(cs[`border${side}Color` as "borderTopColor"]);
      }
      for (const v of vals) if (v && v !== "rgba(0, 0, 0, 0)" && /^(rgba?|oklch)\(/.test(v)) out.add(v);
    }
    return [...out];
  }, root);
}

async function family(page: Page, name: "ok" | "err"): Promise<string[]> {
  return [await probe(page, `var(--state-${name})`), await probe(page, `var(--state-${name}-on)`), await probe(page, `var(--state-${name}-tint)`)];
}

const NO_STYLE = "[style]:not(#__next-route-announcer__):not(next-route-announcer)";
const REAL_ALERT = '[role="alert"]:not(#__next-route-announcer__)';

async function gotoAudit(page: Page, query = ""): Promise<void> {
  await page.goto(`${UI_URL}/audit${query}`, { waitUntil: "load" });
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible({ timeout: 15_000 });
}
async function gotoReport(page: Page, taskId: string): Promise<void> {
  await page.goto(`${UI_URL}/tasks/${taskId}/verification`, { waitUntil: "load" });
  await expect(page.getByTestId("report-verdict")).toBeVisible({ timeout: 15_000 });
}

/** Left-rail facts of a check row's first cell. */
async function rowRail(page: Page, rowText: string): Promise<{ w: string; c: string; bgs: string[] }> {
  return page.locator("tr.check-row").filter({ hasText: rowText }).first().evaluate((tr) => ({
    w: getComputedStyle(tr.querySelector("td")!).borderLeftWidth,
    c: getComputedStyle(tr.querySelector("td")!).borderLeftColor,
    bgs: Array.from(tr.querySelectorAll("td")).map((td) => getComputedStyle(td).backgroundColor),
  }));
}

// ── static / suite-ref guards ─────────────────────────────────────────────────────────────────

test("[TC-5.1] suite-ref: mvp audit.spec.ts and the TC-21.x api/integration carriers run UNMODIFIED", async () => {
  // characterization: TC-21.2/21.3/21.4/21.8/21.9/21.10 live in these files; S5 is presentation-only
  for (const f of [
    "frontend/tests/e2e/audit.spec.ts",
    "tests/api/test_audit.py",
    "tests/integration/core/test_audit_api_surfaces.py",
  ]) {
    expectZeroDiff(f);
  }
});

test("[TC-5.4] suite-ref: mvp verification.spec.ts (TC-22.1/22.3/22.4/22.6/22.7) and VerificationReportView.tsx are byte-identical to the base", async () => {
  // characterization: the report component carries the tabIndex scroll wrapper the plan forbids touching
  for (const f of [
    "frontend/tests/e2e/verification.spec.ts",
    "frontend/src/components/VerificationReportView.tsx",
    "tests/api/test_verification.py",
  ]) {
    expectZeroDiff(f);
  }
  expect((nowSource("frontend/src/components/VerificationReportView.tsx").match(/tabIndex=\{0\}/g) ?? []).length, "scroll wrapper kept").toBe(1);
});

test("[TC-5.7] page markup contracts intact for /audit and the verification page (class-level only)", async () => {
  // characterization: ids, roles, test-ids, accessible names, copy literals unchanged vs the base
  expectMarkupContractIntact("frontend/src/app/audit/page.tsx");
  expectMarkupContractIntact("frontend/src/app/tasks/[id]/verification/page.tsx");
});

test("[TC-5.3] frontend diff vs base adds no emoji and no non-SVG icon glyphs (ban-list, text-truthful export)", async () => {
  // characterization: scan the added lines of the whole frontend/src diff
  const diff = execFileSync("git", ["diff", BASE, "-U0", "--", "frontend/src"], { cwd: REPO, encoding: "utf8", maxBuffer: 32 * 1024 * 1024 });
  const added = diff.split("\n").filter((l) => l.startsWith("+") && !l.startsWith("+++"));
  const offenders = added.filter((l) => /\p{Extended_Pictographic}/u.test(l.replace(/[●·—…⇥⍽]/g, "")));
  expect(offenders, "no emoji / pictographs in added frontend lines").toEqual([]);
  const imgs = added.filter((l) => /<img\b|\.(png|jpe?g|gif|ico)\b/i.test(l));
  expect(imgs, "no raster icon references added").toEqual([]);
});

// ── TC-5.1: audit table region, opaque sticky header ──────────────────────────────────────────

test("[TC-5.1] /audit: hairline .table-scroll region; sticky th is opaque (alpha 1, white surface) before and during scroll at 1280px; (task, seq) order equals the API", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 360 }); // 70vh cap ~252px forces the region to scroll
  await loginOperator(page);
  await gotoAudit(page);
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");

  const region = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>(".table-scroll")!;
    const s = getComputedStyle(el);
    return { bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, shadow: s.boxShadow, sh: el.scrollHeight, ch: el.clientHeight, tab: el.getAttribute("tabindex") };
  });
  expect(region.bw).toBe("1px"); // characterization
  expect(region.bc).toBe(border); // characterization
  expect(region.bg, "rows render on the white content surface").toBe(surface); // characterization
  expect(region.shadow, "flat region").toBe("none"); // characterization
  expect(region.tab, "keyboard scroll region").toBe("0"); // characterization
  expect(region.sh, "the trail overflows the capped region (precondition for the sticky measure)").toBeGreaterThan(region.ch);

  const readTh = () =>
    page.evaluate(() => {
      const box = document.querySelector<HTMLElement>(".table-scroll")!;
      const ths = Array.from(box.querySelectorAll<HTMLElement>("table.grid thead th"));
      const top = box.getBoundingClientRect().top;
      return ths.map((th) => {
        const cs = getComputedStyle(th);
        const r = th.getBoundingClientRect();
        const hit = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
        return { bg: cs.backgroundColor, pos: cs.position, gap: Math.abs(r.top - top - box.clientTop), paints: hit === th || (hit !== null && th.contains(hit)), tt: cs.textTransform };
      });
    });
  for (const phase of ["rest", "scrolled"] as const) {
    if (phase === "scrolled") await page.locator(".table-scroll").evaluate((e) => { e.scrollTop = e.scrollHeight; });
    const ths = await readTh();
    expect(ths.length).toBe(5);
    for (const th of ths) {
      expect(th.pos, `${phase}: th is sticky`).toBe("sticky"); // characterization
      expect(alphaOf(th.bg), `${phase}: sticky th computed alpha = 1 (${th.bg})`).toBe(1);
      expect(th.bg, `${phase}: sticky th paints the white content surface`).toBe(surface);
      expect(th.gap, `${phase}: th stays pinned to the region top`).toBeLessThanOrEqual(2); // characterization
      expect(th.paints, `${phase}: th is the topmost painter at its own center (no row bleeds through)`).toBe(true);
      expect(th.tt, "sentence case headers").toBe("none"); // characterization
    }
  }

  // TC-21.8 ordering: the rendered hash column equals the API order, row for row
  const api = (await (await page.request.get(`${UI_URL}/api/audit`)).json()) as { items: { hash: string }[] };
  const shown = await page.locator("table.audit-table tbody td:nth-child(5)").allInnerTexts();
  expect(shown.map((h) => h.trim())).toEqual(api.items.map((e) => e.hash)); // characterization
  expect(await page.evaluate((s) => document.querySelectorAll(s).length, NO_STYLE), "zero [style] attributes").toBe(0); // characterization
});

// ── TC-5.2: mono tabular payload / hash cells ─────────────────────────────────────────────────

test("[TC-5.2] audit payload values and hash cells render mono with tabular-nums; the 64-hex digest is unchanged", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoAudit(page);
  const facts = await page.evaluate(() => {
    const monoStack = getComputedStyle(document.documentElement).getPropertyValue("--font-mono").trim();
    const font = (el: Element) => ({ ff: getComputedStyle(el).fontFamily, tn: getComputedStyle(el).fontVariantNumeric });
    const hash = Array.from(document.querySelectorAll("table.audit-table tbody td:nth-child(5) code.mono"));
    const keys = Array.from(document.querySelectorAll("table.audit-table .chip > code.mono"));
    const values = Array.from(document.querySelectorAll("table.audit-table .chip > span"));
    return {
      monoStack,
      hashText: hash.map((e) => e.textContent ?? ""),
      hash: hash.slice(0, 1).map(font),
      keys: keys.slice(0, 1).map(font),
      values: values.map(font),
      time: font(document.querySelector("table.audit-table tbody td:nth-child(1)")!),
    };
  });
  expect(facts.hashText.length).toBeGreaterThan(0);
  for (const h of facts.hashText) expect(h).toMatch(/^[0-9a-f]{64}$/); // characterization: HashDisplay untouched
  const monoFirst = facts.monoStack.split(",")[0]!.trim().replace(/^"|"$/g, "");
  expect(facts.hash[0]!.ff, "hash cell mono").toContain(monoFirst); // characterization
  expect(facts.hash[0]!.tn).toContain("tabular-nums"); // characterization
  expect(facts.keys[0]!.ff).toContain(monoFirst); // characterization
  expect(facts.time.tn, "timestamps tabular").toContain("tabular-nums"); // characterization
  expect(facts.values.length, "seeded payloads render value spans").toBeGreaterThan(0);
  for (const v of facts.values) {
    expect(v.ff, `payload value renders in the mono stack (${v.ff})`).toContain(monoFirst); // S5 NEW
    expect(v.tn, "payload value tabular-nums").toContain("tabular-nums"); // S5 NEW
  }
});

// ── TC-5.3: export path and read-only auditor ─────────────────────────────────────────────────

test("[TC-5.3] export path: operator download is a JSON array with chain fields and the dated filename; auditor page carries no export control", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoAudit(page);
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export JSON" }).click(); // characterization: label unchanged
  const file = await download;
  expect(file.suggestedFilename()).toMatch(/^audit-\d{4}-\d{2}-\d{2}\.json$/); // characterization
  const body = JSON.parse(fs.readFileSync((await file.path())!, "utf8")) as Array<Record<string, unknown>>;
  expect(Array.isArray(body)).toBe(true);
  expect(body.length).toBeGreaterThan(5);
  for (const k of ["event_type", "hash"]) expect(Object.keys(body[0]!)).toContain(k); // characterization

  // the export control is a pill (class-level restyle around export only)
  const btn = await page.getByRole("button", { name: "Export JSON" }).evaluate((e) => ({ r: parseFloat(getComputedStyle(e).borderTopLeftRadius), h: e.getBoundingClientRect().height }));
  expect(btn.r).toBeGreaterThanOrEqual(btn.h / 2); // characterization (S1 global pill)

  await page.context().clearCookies();
  await loginAuditor(page);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "load" });
  await expect(page.locator("table.audit-table tbody tr").first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Export JSON" })).toHaveCount(0); // characterization
});

// ── TC-5.4: verification report rows, teal vs coral, loudest mismatch ─────────────────────────

test("[TC-5.4] pass report: hairline flat panel; every check row wears the 3px teal rail; Record column nowrap; sticky th opaque", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoReport(page, ids.succeeded);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification passed"); // characterization
  const ok = await probe(page, "var(--state-ok)");
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");

  const panel = await page.evaluate(() => {
    const s = getComputedStyle(document.querySelector("main section.card")!);
    return { shadow: s.boxShadow, bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, r: parseFloat(s.borderTopLeftRadius) };
  });
  expect(panel.shadow, "flat bento").toBe("none"); // characterization
  expect(panel.bw).toBe("1px"); // characterization
  expect(panel.bc).toBe(border); // characterization
  expect(panel.bg).toBe(surface); // characterization
  expect(panel.r).toBeGreaterThanOrEqual(12); // characterization

  const rows = await page.locator("tr.check-row").evaluateAll((trs) =>
    trs.map((tr) => ({ w: getComputedStyle(tr.querySelector("td")!).borderLeftWidth, c: getComputedStyle(tr.querySelector("td")!).borderLeftColor, nowrap: getComputedStyle(tr.querySelector("td")!).whiteSpace })),
  );
  expect(rows.length).toBe(3);
  for (const r of rows) {
    expect(r.nowrap, "Record column never wraps").toBe("nowrap"); // characterization
    expect(r.w, "pass row: 3px status rail").toBe("3px"); // S5 NEW
    expect(r.c, "pass row rail is teal (--state-ok)").toBe(ok); // S5 NEW
  }
  const th = await page.locator("main .table-scroll thead th").first().evaluate((e) => ({ bg: getComputedStyle(e).backgroundColor, pos: getComputedStyle(e).position }));
  expect(th.pos).toBe("sticky"); // characterization
  expect(alphaOf(th.bg), "report sticky th alpha = 1").toBe(1);
  expect(th.bg).toBe(surface);
  expect(await page.evaluate((s) => document.querySelectorAll(s).length, NO_STYLE)).toBe(0); // characterization
});

test("[TC-5.4] failed report: fail rows coral, pass rows teal and distinct, the mismatch highlight is the loudest rendered element", async ({ page }) => {
  const ids = seed("all_states") as unknown as { FAILED_VERIFY: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoReport(page, ids.FAILED_VERIFY);
  await expect(page.getByTestId("report-verdict")).toHaveText("Verification failed"); // characterization
  const ok = await probe(page, "var(--state-ok)");
  const err = await probe(page, "var(--state-err)");
  const errTint = await probe(page, "var(--state-err-tint)");

  const pass = await rowRail(page, "customer");
  const fail = await rowRail(page, "amount");
  expect(pass.w).toBe("3px"); // S5 NEW
  expect(fail.w).toBe("3px"); // S5 NEW
  expect(pass.c, "pass row teal").toBe(ok); // S5 NEW
  expect(fail.c, "fail row coral").toBe(err); // S5 NEW
  expect(pass.c, "pass and fail rows are distinct").not.toBe(fail.c);
  for (const bg of fail.bgs) expect(bg, "the failing row's cells are the err-tint highlight").toBe(errTint); // S5 NEW
  for (const bg of pass.bgs) expect(bg, "pass rows never wear the err tint").not.toBe(errTint); // characterization

  // the status badges keep their family tints (verdict is not color-only: text says pass/fail)
  const badges = await page.locator("tr.check-row .badge").evaluateAll((bs) => bs.map((b) => ({ t: b.textContent!.trim(), bg: getComputedStyle(b).backgroundColor })));
  const okTint = await probe(page, "var(--state-ok-tint)");
  for (const b of badges) expect(b.bg, `${b.t} badge on its family tint`).toBe(b.t === "pass" ? okTint : errTint); // characterization

  // loudest rendered element on the paper ground is coral
  const fam = await family(page, "err");
  const colors = await drawnColors(page);
  const loudest = colors.slice().sort((a, b) => chromaOf(b) - chromaOf(a))[0]!;
  expect(fam, `the highest-chroma drawn color must be in the coral family (got ${loudest})`).toContain(loudest);
  const shouty = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>("main *")).filter((e) => getComputedStyle(e).textTransform === "uppercase").length);
  expect(shouty, "no uppercase-transformed text").toBe(0); // characterization
});

// ── TC-5.5: combined filters ──────────────────────────────────────────────────────────────────

test("[TC-5.5] combined task + event-type filters equal the API subset; the event-type filter is a pill control", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoAudit(page, `?task_id=${ids.succeeded}`);
  await page.getByLabel("Event type").selectOption("task.state_changed");
  await page.waitForURL(/event_type=task\.state_changed/);
  await expect(page.locator("table.audit-table tbody td:nth-child(3)", { hasText: "task.state_changed" }).first()).toBeVisible({ timeout: 15_000 });
  const types = await page.locator("table.audit-table tbody td:nth-child(3)").allInnerTexts();
  expect(types.length).toBeGreaterThan(0);
  expect(types.every((t) => t.trim() === "task.state_changed")).toBe(true); // characterization
  const api = (await (await page.request.get(`${UI_URL}/api/audit?task_id=${ids.succeeded}&event_type=task.state_changed`)).json()) as { items: { hash: string }[] };
  const shown = await page.locator("table.audit-table tbody td:nth-child(5)").allInnerTexts();
  expect(shown.map((h) => h.trim())).toEqual(api.items.map((e) => e.hash)); // characterization
  await expect(page.locator(".chip.mono", { hasText: `task ${ids.succeeded.slice(0, 8)}` })).toHaveCount(1); // characterization (nbsp-insensitive below)
  const sel = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>("#event-type")!;
    const s = getComputedStyle(el);
    return { r: parseFloat(s.borderTopLeftRadius), h: el.getBoundingClientRect().height, bw: s.borderTopWidth };
  });
  expect(sel.r, "audit event-type filter: pill radius").toBeGreaterThanOrEqual(sel.h / 2); // S5 NEW
  expect(sel.bw).toBe("1px"); // characterization
});

// ── TC-5.6: load failures never read as empty / unknown ───────────────────────────────────────

test("[TC-5.6] failed audit fetch and failed report fetch render the coral-rail error state with Retry, never an empty table or blank/unknown verdict", async ({ page }) => {
  const ids = seed("base") as unknown as { succeeded: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const err = await probe(page, "var(--state-err)");
  const fail = (route: import("@playwright/test").Route) =>
    route.request().method() === "GET"
      ? route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "INTERNAL", message: "boom" } }) })
      : route.fallback();

  const auditRx = /\/api\/audit(\?|$)/;
  await page.route(auditRx, fail);
  await page.goto(`${UI_URL}/audit`, { waitUntil: "load" });
  const a = page.locator(REAL_ALERT).first();
  await expect(a).toBeVisible({ timeout: 15_000 });
  await expect(a).toContainText("not an empty trail");
  expect(await a.evaluate((e) => ({ w: getComputedStyle(e).borderLeftWidth, c: getComputedStyle(e).borderLeftColor }))).toEqual({ w: "3px", c: err }); // characterization
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  expect(await page.locator(".empty-state").count(), "error and empty are mutually exclusive").toBe(0);
  expect(await page.locator("table.audit-table").count(), "never an empty audit table").toBe(0);
  await page.unroute(auditRx, fail);

  const repRx = new RegExp(`/api/tasks/${ids.succeeded}/verification$`);
  await page.route(repRx, fail);
  await page.goto(`${UI_URL}/tasks/${ids.succeeded}/verification`, { waitUntil: "load" });
  const r = page.locator(REAL_ALERT).first();
  await expect(r).toBeVisible({ timeout: 15_000 });
  await expect(r).toContainText("verdict is unknown, not absent");
  expect(await r.evaluate((e) => ({ w: getComputedStyle(e).borderLeftWidth, c: getComputedStyle(e).borderLeftColor }))).toEqual({ w: "3px", c: err }); // characterization
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  expect(await page.getByTestId("report-verdict").count(), "no verdict element in the failure state").toBe(0); // characterization
  expect(await page.locator("tr.check-row").count()).toBe(0);
  expect(await page.locator(".empty-state").count(), "never the 'no report yet' line").toBe(0);
  expect(await page.getByText(/unknown verdict/i).count()).toBe(0);
});

// ── TC-5.7: pending / absent / unknown stay DOM-distinct ──────────────────────────────────────

test("[TC-5.7] pending, no-report and unknown-task states keep server-stated wording, stay DOM-distinct from the load-failure treatment, and the pending panel is a flat bento panel", async ({ page }) => {
  const ids = seed("all_states") as unknown as { [k: string]: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const border = await probe(page, "var(--border)");

  await page.goto(`${UI_URL}/tasks/${ids.VERIFYING}/verification`, { waitUntil: "load" });
  const pending = page.getByTestId("report-verdict");
  await expect(pending).toContainText("Verification pending — the verifier has not completed its checks yet."); // characterization
  expect(await page.locator(`${REAL_ALERT}, .error-state`).count(), "pending is not the failure treatment").toBe(0); // characterization
  expect(await page.locator("tr.check-row").count()).toBe(0);
  const bento = await pending.evaluate((e) => {
    const s = getComputedStyle(e);
    return { r: parseFloat(s.borderTopLeftRadius), bw: s.borderTopWidth, bc: s.borderTopColor, shadow: s.boxShadow };
  });
  expect(bento.bw).toBe("1px"); // characterization
  expect(bento.bc).toBe(border); // characterization
  expect(bento.shadow, "flat").toBe("none"); // characterization
  expect(bento.r, "pending panel is a bento panel (radius >= 12px)").toBeGreaterThanOrEqual(12); // S5 NEW

  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}/verification`, { waitUntil: "load" });
  await expect(page.getByText("No verification report yet.")).toBeVisible({ timeout: 15_000 }); // characterization
  expect(await page.locator(".empty-state").count()).toBe(1);
  expect(await page.locator(`${REAL_ALERT}, .error-state`).count(), "absent is not the failure treatment").toBe(0);

  await page.goto(`${UI_URL}/tasks/${ids.CANCELLED}/verification`, { waitUntil: "load" });
  await expect(page.getByText("No verification report yet.")).toBeVisible({ timeout: 15_000 }); // characterization: 404 VERIFICATION_NOT_AVAILABLE degrades to the same line

  await page.goto(`${UI_URL}/tasks/00000000-0000-4000-8000-000000000000/verification`, { waitUntil: "load" });
  await expect(page.getByRole("heading", { name: "Task not found" })).toBeVisible({ timeout: 15_000 }); // characterization
  expect(await page.locator(`${REAL_ALERT}, .error-state`).count(), "unknown id is not the generic failure treatment").toBe(0);
});

// ── TC-5.8: safety-violation banner ───────────────────────────────────────────────────────────

test("[TC-5.8] non-draft safety violation: the coral banner carries the 3px rail and is the loudest element on the page", async ({ page }) => {
  test.setTimeout(300_000); // fr48_all seed is slow (~170s measured)
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoReport(page, ids.tasks.VERIFICATION_FAILED!);
  const banner = page.getByTestId("safety-banner");
  await expect(banner).toContainText(/non-draft/i); // characterization
  await expect(banner).toHaveAttribute("role", "alert"); // characterization
  const err = await probe(page, "var(--state-err)");
  const errTint = await probe(page, "var(--state-err-tint)");
  const b = await banner.evaluate((e) => {
    const s = getComputedStyle(e);
    return { bg: s.backgroundColor, lw: s.borderLeftWidth, lc: s.borderLeftColor };
  });
  expect(b.bg, "banner on the err tint").toBe(errTint); // characterization
  expect(b.lw, "banner wears the 3px status rail").toBe("3px"); // S5 NEW
  expect(b.lc, "banner rail is coral").toBe(err); // S5 NEW
  const fam = await family(page, "err");
  const colors = await drawnColors(page);
  const loudest = colors.slice().sort((x, y) => chromaOf(y) - chromaOf(x))[0]!;
  expect(fam, `the highest-chroma drawn color must be in the coral family (got ${loudest})`).toContain(loudest);
  expect(await page.getByText(/force-finalized/i).first().isVisible()).toBe(true); // characterization
});

// ── TC-5.9: whitespace / lookalike markers on paper ───────────────────────────────────────────

test("[TC-5.9] whitespace markers stay visible and exact; nothing coral competes in a passing report, and its rows are teal", async ({ page }) => {
  const ids = seed("report_whitespace") as unknown as { task: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await gotoReport(page, ids.task);
  const row = page.locator("tr.check-row").filter({ hasText: "customer" });
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("Beta⇥Heating"); // characterization
  await expect(row.locator('[data-testid="check-expected"]')).toContainText("·Ltd·"); // characterization
  await expect(row.locator('[data-testid="check-actual"]')).toContainText("⍽"); // characterization
  expect(await page.locator(".ws-marker").count()).toBeGreaterThanOrEqual(6); // characterization
  const marker = await page.locator(".ws-marker").first().evaluate((e) => ({ fw: Number(getComputedStyle(e).fontWeight), vis: getComputedStyle(e).visibility, op: getComputedStyle(e).opacity }));
  expect(marker.fw, "markers stay bold").toBeGreaterThanOrEqual(700); // characterization
  expect(marker.vis).toBe("visible");
  expect(marker.op).toBe("1");

  // a passing report draws no coral anywhere; the only chromatic family is teal
  const errFam = await family(page, "err");
  const okFam = await family(page, "ok");
  for (const c of await drawnColors(page)) {
    expect(errFam, `no err-family color in a passing report (${c})`).not.toContain(c); // characterization
    if (chromaOf(c) >= 0.03) expect(okFam, `any chromatic color is teal-family (${c})`).toContain(c); // characterization
  }
  const ok = await probe(page, "var(--state-ok)");
  const rail = await rowRail(page, "customer");
  expect(rail.w).toBe("3px"); // S5 NEW
  expect(rail.c, "pass row is teal").toBe(ok); // S5 NEW
});
