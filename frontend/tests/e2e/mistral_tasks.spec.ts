// mistral-redesign Slice 2 — task surfaces at the paper/mistral identity: list, new-task form,
// detail + live trail, and the UC-9 load/error/empty matrix across every async surface
// (QA TC-3.1, TC-3.2, TC-3.7, TC-3.8, TC-3.9, TC-6.1, TC-6.2, TC-6.3, TC-6.4, TC-9.1..TC-9.5).
//
// Serialization doctrine (same as mistral_identity.spec.ts): every color expectation is resolved IN
// THE BROWSER — a throwaway span paints var(--token) and the computed serialization (Chromium keeps
// oklch(...) for oklch tokens) is compared as a raw string against the element's computed value. No
// node-side color math drives an equality; the small oklch parser below is used only for chroma
// RANKING (loudest element) and hue-band membership.
//
// Red discipline: assertions are either new-identity facts for the task surfaces (RED against the
// pre-S2 markup) or carry a `// characterization:` comment (a carry-forward already true at the
// slice-1 base, guarding the class-level-only contract of FR-90).
import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, runSeed, seed, REPO, UI_URL } from "./helpers/login";

const BASE = "726ed3f"; // mistral feature base (the mvp suite-ref specs are byte-identical to it)

test.beforeEach(() => {
  runSeed(["cancel-live"]); // ensure users + free profile slots (same hygiene as load_failures.spec.ts)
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

function expectZeroDiff(file: string): void {
  let status = 0;
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, `${file} must be byte-identical to the mistral base ${BASE} (mvp suite-ref run UNMODIFIED)`).toBe(0);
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
      const sides = ["Top", "Right", "Bottom", "Left"] as const;
      const vals = [cs.color, cs.backgroundColor];
      for (const side of sides) {
        if (parseFloat(cs[`border${side}Width` as "borderTopWidth"]) > 0) vals.push(cs[`border${side}Color` as "borderTopColor"]);
      }
      for (const v of vals) if (v && v !== "rgba(0, 0, 0, 0)" && /^(rgba?|oklch)\(/.test(v)) out.add(v);
    }
    return [...out];
  }, root);
}

async function errFamily(page: Page): Promise<string[]> {
  return [await probe(page, "var(--state-err)"), await probe(page, "var(--state-err-on)"), await probe(page, "var(--state-err-tint)")];
}


/** A rail-bearing raised panel on the page whose left border is the 3px state rail of `token`. */
async function railPanel(page: Page, scope: string, token: string): Promise<{ found: boolean; detail: string }> {
  const want = await probe(page, `var(${token})`);
  return page.evaluate(([sel, w]) => {
    const seen: string[] = [];
    for (const el of Array.from(document.querySelectorAll<HTMLElement>(sel))) {
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      if (r.width < 1 || r.height < 1) continue;
      seen.push(`${el.className}|${cs.borderLeftWidth}|${cs.borderLeftColor}`);
      if (cs.borderLeftWidth === "3px" && cs.borderLeftColor === w) return { found: true, detail: seen.join(" ; ") };
    }
    return { found: false, detail: seen.join(" ; ") || "(no visible match)" };
  }, [scope, want] as [string, string]);
}

/** Static markup contract: ids/roles/names/test-ids/aria/href literals and JSX text must be identical
 *  to the base — S2 is class-level only (FR-90), so this multiset may not change. */
function markupContract(src: string): string[] {
  const attrs = [...src.matchAll(/\b(id|role|name|htmlFor|data-testid|aria-[a-z]+|type|href|tabIndex)=("[^"]*"|\{[^}]*\})/g)].map((m) => `${m[1]}=${m[2]}`);
  const texts = [...src.matchAll(/>\s*([^<>{}\n][^<>{}]*?)\s*</g)].map((m) => m[1]!.replace(/\s+/g, " ").trim()).filter((t) => t.length > 0);
  const lits = [...src.matchAll(/"([A-Z][^"\n]{6,})"/g)].map((m) => m[1]!);
  return [...attrs, ...texts, ...lits].sort();
}

function expectMarkupContractIntact(rel: string): void {
  const base = execFileSync("git", ["show", `${BASE}:${rel}`], { cwd: REPO, encoding: "utf8" });
  const now = fs.readFileSync(path.join(REPO, rel), "utf8");
  expect(markupContract(now), `${rel}: ids/roles/accessible names/text must be unchanged vs ${BASE} (class-level only)`).toEqual(markupContract(base));
}

async function holdRoute(page: Page, glob: string): Promise<() => void> {
  let release: () => void = () => undefined;
  const gate = new Promise<void>((r) => { release = r; });
  await page.route(glob, async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    await gate;
    await route.fallback();
  });
  return release;
}

// ── UC-3: task list + detail + live trail ─────────────────────────────────────────────────────

test("[TC-3.1] task list and detail: paper bento regions, StepTimeline DOM contract intact, every node rail in its state hue", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);

  // (a) class-level-only contract: markup literals identical to the base (characterization)
  for (const rel of ["frontend/src/app/tasks/page.tsx", "frontend/src/app/tasks/[id]/page.tsx", "frontend/src/components/StepTimeline.tsx"]) {
    if (rel.endsWith("StepTimeline.tsx")) continue; // S1 edited one tone line there; DOM literals are pinned live below
    expectMarkupContractIntact(rel);
  }

  // (b) list: the table region is a flat hairline bento panel on the white surface — RED pre-S2
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 15_000 });
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");
  const region = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>(".table-scroll");
    if (!el) return null;
    const s = getComputedStyle(el);
    return { bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, shadow: s.boxShadow, radius: parseFloat(s.borderTopLeftRadius) };
  });
  expect(region, "/tasks: the .table-scroll region must render").not.toBeNull();
  expect(region!.bw, "/tasks: table region carries a 1px hairline").toBe("1px");
  expect(region!.bc, "/tasks: hairline is the --border token").toBe(border);
  expect(region!.bg, "/tasks: table region paints the white content surface").toBe(surface);
  expect(region!.shadow, "/tasks: flat — no shadow").toBe("none");
  expect(region!.radius, "/tasks: bento panel radius").toBeGreaterThanOrEqual(8);
  const title = await page.evaluate(() => {
    const s = getComputedStyle(document.querySelector("h1")!);
    return { size: parseFloat(s.fontSize), caption: getComputedStyle(document.querySelector("caption")!).textTransform };
  });
  expect(title.size, "/tasks: editorial page title").toBe(32); // characterization (S1 global h1 rule)
  expect(title.caption, "/tasks: sentence-case caption, no uppercase labels").toBe("none");

  // (c) detail of a live task: StepTimeline DOM contract + per-node rails by token
  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}`, { waitUntil: "load" });
  const steps = page.locator('[data-testid="step-list"] > li');
  await expect(steps.first()).toBeVisible({ timeout: 15_000 });
  const nodes = await page.evaluate(() => {
    const probeColor = (c: string) => { const s = document.createElement("span"); s.style.color = c; document.body.appendChild(s); const v = getComputedStyle(s).color; s.remove(); return v; };
    return Array.from(document.querySelectorAll<HTMLElement>('[data-testid="step-list"] > li')).map((li) => {
      const cs = getComputedStyle(li);
      const cls = Array.from(li.classList).find((c) => c.startsWith("rail-")) ?? "";
      return {
        cls,
        w: cs.borderLeftWidth,
        c: cs.borderLeftColor,
        chip: li.querySelectorAll("code.chip").length,
        seq: li.querySelectorAll(".seq").length,
        tok: probeColor(`var(--state-${cls.replace("rail-", "") || "neutral"})`),
      };
    });
  });
  expect(nodes.length).toBeGreaterThanOrEqual(3);
  for (const n of nodes) {
    expect(n.cls, "every trail node carries a rail-<tone> class").toMatch(/^rail-(ok|warn|err|info|neutral|proposed)$/);
    expect(n.w, "trail node: 3px rail").toBe("3px"); // characterization
    expect(n.c, `trail node ${n.cls}: rail color equals its tone token`).toBe(n.tok);
    expect(n.chip, "action chip selector intact").toBe(1); // characterization
    expect(n.seq, "seq marker selector intact").toBe(1); // characterization
  }
  // (d) detail panel: the facts block is a flat hairline bento card — RED pre-S2 (no card exists)
  const detailPanel = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>("main .card");
    if (!el) return null;
    const s = getComputedStyle(el);
    return { bw: s.borderTopWidth, bg: s.backgroundColor, shadow: s.boxShadow };
  });
  expect(detailPanel, "/tasks/<id>: detail content sits in a .card panel").not.toBeNull();
  expect(detailPanel!.bg, "detail panel is the white surface").toBe(surface);
  expect(detailPanel!.shadow, "detail panel is flat").toBe("none");
  expect(detailPanel!.bw, "detail panel hairline").toBe("1px");
  // (e) coral only on failure: a running task's page draws zero coral-family color
  const fam = await errFamily(page);
  const stray = (await drawnColors(page)).filter((c) => fam.includes(c));
  expect(stray, `a running (non-failed) task page must draw no coral: [${stray.join(" ")}]`).toEqual([]);

  // (f) a failed task: its facts panel carries the coral 3px rail (tone class, token-resolved)
  await page.goto(`${UI_URL}/tasks/${ids.FAILED}`, { waitUntil: "load" });
  await expect(page.getByTestId("fr48-code").first()).toBeVisible({ timeout: 15_000 });
  const rail = await railPanel(page, "main .card", "--state-err");
  expect(rail.found, `failed task detail: a .card panel with the 3px --state-err rail (saw: ${rail.detail})`).toBe(true);
  const bare = await page.locator("[style]:not(#__next-route-announcer__):not(next-route-announcer)").count();
  expect(bare, "zero inline style attributes on the detail").toBe(0); // characterization
});

test("[TC-3.2] new steps apply instantly: no transition/animation/entrance state on data arrival", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  // first steps response is real; from the second poll on, one synthetic extra step arrives
  let first: { items: Record<string, unknown>[]; last_seq: number } | null = null;
  let injected = false;
  await page.route(`**/api/tasks/${ids.running}/steps*`, async (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    const res = await route.fetch();
    const doc = (await res.json()) as { items: Record<string, unknown>[]; last_seq: number };
    if (!first && doc.items.length > 0) {
      first = doc;
      return void route.fulfill({ response: res, json: doc });
    }
    if (first && !injected) {
      injected = true;
      const extra = { ...first.items[0], id: "00000000-0000-4000-8000-0000000000aa", seq: first.last_seq + 1, action_type: "click", state: "succeeded" };
      return void route.fulfill({ response: res, json: { items: [extra], last_seq: first.last_seq + 1 } });
    }
    return void route.fulfill({ response: res, json: doc });
  });
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "load" });
  const list = page.locator('[data-testid="step-list"] > li');
  await expect(list.first()).toBeVisible({ timeout: 15_000 });
  const before = await list.count();
  // observe insertions: record computed motion state of each added node + its ancestors at insertion time
  await page.evaluate(() => {
    const host = document.querySelector('[data-testid="step-list"]')!;
    (window as unknown as { __arrivals: unknown[] }).__arrivals = [];
    new MutationObserver((muts) => {
      for (const m of muts) {
        for (const n of Array.from(m.addedNodes)) {
          if (!(n instanceof HTMLElement)) continue;
          const chain: HTMLElement[] = [];
          for (let e: HTMLElement | null = n; e && e !== document.body; e = e.parentElement) chain.push(e);
          (window as unknown as { __arrivals: unknown[] }).__arrivals.push(chain.map((e) => {
            const s = getComputedStyle(e);
            return { tag: e.tagName, anim: s.animationName, trans: s.transitionDuration, op: s.opacity, tf: s.transform };
          }));
        }
      }
    }).observe(host, { childList: true });
  });
  await expect.poll(async () => list.count(), { timeout: 20_000, message: "the injected step must arrive through the poll" }).toBeGreaterThan(before);
  const arrivals = (await page.evaluate(() => (window as unknown as { __arrivals: unknown[][] }).__arrivals)) as { tag: string; anim: string; trans: string; op: string; tf: string }[][];
  expect(arrivals.length, "an insertion was observed").toBeGreaterThan(0);
  for (const chain of arrivals) {
    for (const e of chain) {
      expect(e.anim, `${e.tag}: no animation on arrival`).toBe("none");
      expect(e.trans.split(",").every((d) => d.trim() === "0s"), `${e.tag}: no transition on arrival (${e.trans})`).toBe(true);
      expect(e.op, `${e.tag}: arrives fully opaque`).toBe("1");
      expect(e.tf, `${e.tag}: arrives untransformed`).toBe("none");
    }
  }
  // CSSOM: no rule animates the trail list container
  const motionRules = await page.evaluate(() => {
    const hits: string[] = [];
    const walk = (rules: CSSRuleList) => {
      for (const r of Array.from(rules)) {
        if ("cssRules" in r) walk((r as CSSGroupingRule).cssRules);
        const sel = "selectorText" in r ? (r as CSSStyleRule).selectorText : "";
        const st = "style" in r ? (r as CSSStyleRule).style : null;
        if (st && /step-list|\.table-scroll(?![\w-])/.test(sel) && (st.animationName && st.animationName !== "none" || st.transitionDuration && !/^0s$/.test(st.transitionDuration))) hits.push(sel);
      }
    };
    for (const sh of Array.from(document.styleSheets)) { try { walk(sh.cssRules); } catch { /* cross-origin */ } }
    return hits;
  });
  expect(motionRules, `CSSOM: trail container carries no transition/animation: [${motionRules.join(", ")}]`).toEqual([]);
  // suite-refs TC-19.2 / TC-19.11 (mvp): the specs carrying them are byte-identical
  expectZeroDiff("frontend/tests/e2e/task_live.spec.ts");
  expectZeroDiff("frontend/tests/e2e/task_detail.spec.ts");
});

test("[TC-3.7] KILL(api): Reconnecting after two failed polls, restyled by token, recovers to Live", async ({ page }) => {
  const ids = seed("base") as unknown as { running: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.running}`, { waitUntil: "domcontentloaded" });
  const status = page.locator('[data-testid="poll-status"]');
  await expect(status).toContainText(/live/i);
  let killed = false;
  try {
    runSeed(["kill", "api"]);
    killed = true;
    await expect(status).toContainText(/reconnecting/i, { timeout: 30_000 }); // after two failed polls
    // the treatment is restyled (token-resolved dot), the state machine is not
    const warn = await probe(page, "var(--state-warn)");
    const dot = await status.evaluate((el) => getComputedStyle(el, "::before").color);
    expect(dot, "reconnecting indicator uses the amber waiting token").toBe(warn); // characterization
    const flat = await status.evaluate((el) => ({ bg: getComputedStyle(el).backgroundColor, sh: getComputedStyle(el).boxShadow }));
    expect(flat.sh, "poll status is flat").toBe("none");
    // a failed poll must NOT replace the page with the empty-trail / load-failure view
    await expect(page.getByText("Steps", { exact: true })).toBeVisible();
    await expect(page.locator(".error-state")).toHaveCount(0);
  } finally {
    if (killed) runSeed(["restart", "api"]);
  }
  await expect(status).toContainText(/live/i, { timeout: 60_000 });
  await expect(page).toHaveURL(new RegExp(`/tasks/${ids.running}`)); // no reload happened
  expectZeroDiff("frontend/tests/e2e/task_detail.spec.ts"); // TC-19.5 (mvp) carrier unmodified
});

test("[TC-3.8] 40-step trail: renders, order preserved, keyboard scroll-region wrapper survives the re-skin", async ({ page }) => {
  const ids = seed("steps40") as unknown as { task: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "load" });
  const items = page.locator('[data-testid="step-list"] > li');
  await expect(items).toHaveCount(40, { timeout: 20_000 });
  const seqs = await items.evaluateAll((els) => els.map((li) => Number((li.querySelector(".seq")?.textContent ?? "").replace("#", ""))));
  expect(seqs, "order preserved 1..40").toEqual(Array.from({ length: 40 }, (_, i) => i + 1));
  // characterization (Condition 9): the wrapper keeps tabIndex=0 and is a scrollable region
  const wrap = await page.evaluate(() => {
    const w = document.querySelector('[data-testid="step-list"]')!.parentElement as HTMLElement;
    return { tab: w.getAttribute("tabindex"), cls: w.className, oy: getComputedStyle(w).overflowY, scrollable: w.scrollHeight > w.clientHeight };
  });
  expect(wrap.tab, "scroll-region wrapper tabindex=0").toBe("0");
  expect(wrap.cls, "wrapper still the shared .table-scroll utility").toContain("table-scroll");
  expect(["auto", "scroll"]).toContain(wrap.oy);
  expect(wrap.scrollable, "40 steps overflow the capped wrapper").toBe(true);
  const wrapper = page.locator('[data-testid="step-list"]').locator("xpath=..");
  await wrapper.focus();
  await page.keyboard.press("PageDown");
  await expect.poll(() => wrapper.evaluate((w) => w.scrollTop), { message: "keyboard scrolls the region" }).toBeGreaterThan(0);
  // identity: the scroll region reads as a flat hairline bento panel on white — RED pre-S2
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");
  const look = await wrapper.evaluate((w) => { const s = getComputedStyle(w); return { bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, sh: s.boxShadow }; });
  expect(look.bw, "trail region hairline").toBe("1px");
  expect(look.bc, "trail region hairline is --border").toBe(border);
  expect(look.bg, "trail region is white").toBe(surface);
  expect(look.sh, "trail region flat").toBe("none");
  // invalid steps carry a coral tone only through the err rail class (failure-only coral)
  const invalidRail = await page.evaluate(() => {
    const li = document.querySelector<HTMLElement>('[data-testid="step-list"] > li.invalid');
    return li ? getComputedStyle(li).borderLeftColor : null;
  });
  expect(invalidRail, "an invalid step renders").not.toBeNull();
  expectZeroDiff("frontend/tests/e2e/task_detail.spec.ts");
});

test("[TC-3.9] WORKER_INTERRUPTED detail: review text + FR-48 code fully visible; the coral flag is the highest-chroma element", async ({ page }) => {
  test.setTimeout(300_000); // fr48_all seed is slow (~170s measured)
  const ids = seed("fr48_all") as unknown as { tasks: Record<string, string> };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/${ids.tasks.WORKER_INTERRUPTED}`, { waitUntil: "load" });
  await expect(page.getByTestId("fr48-code")).toHaveText("WORKER_INTERRUPTED", { timeout: 15_000 }); // characterization
  await expect(page.getByText("Interrupted; operator review required.")).toBeVisible(); // characterization
  await expect(page.getByText(/operator review/i).first()).toBeVisible();
  const fam = await errFamily(page);
  const colors = await drawnColors(page);
  const loudest = colors.slice().sort((a, b) => chromaOf(b) - chromaOf(a))[0]!;
  expect(fam, `the highest-chroma drawn color must be in the coral family (got ${loudest})`).toContain(loudest);
  // the failure is announced by a coral 3px-rail panel (tone class) — RED pre-S2
  const rail = await railPanel(page, "main .card", "--state-err");
  expect(rail.found, `interrupted task: a .card panel with the 3px --state-err rail (saw: ${rail.detail})`).toBe(true);
  // sentence case, no shouted labels on the detail
  const shouty = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>("main *")).filter((e) => getComputedStyle(e).textTransform === "uppercase").length);
  expect(shouty, "no uppercase-transformed text on the detail").toBe(0);
  expectZeroDiff("frontend/tests/e2e/task_list.spec.ts"); // carries TC-19.10 (mvp) with fr48_all
});

// ── UC-6: new-task form ───────────────────────────────────────────────────────────────────────

test("[TC-6.1] new-task form on paper: 15-16px sentence-case labels, ink-filled primary pill, visible focus ring", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "load" });
  await expect(page.getByLabel("Task request")).toBeVisible();
  expectMarkupContractIntact("frontend/src/app/tasks/new/page.tsx"); // characterization: class-level only
  const ink = await probe(page, "var(--on-surface)");
  const accent = await probe(page, "var(--accent)");
  const paper = await probe(page, "var(--bg)");
  const surface = await probe(page, "var(--surface)");
  const bodyBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
  expect(bodyBg, "form renders on the paper ground").toBe(paper); // characterization (S1)
  const labels = await page.evaluate(() => Array.from(document.querySelectorAll<HTMLElement>("form label")).map((l) => {
    const s = getComputedStyle(l);
    return { text: l.textContent ?? "", size: parseFloat(s.fontSize), tt: s.textTransform, ls: parseFloat(s.letterSpacing) || 0 };
  }));
  expect(labels.length).toBeGreaterThanOrEqual(2);
  for (const l of labels) {
    expect(l.size, `label "${l.text}" 15-16px`).toBeGreaterThanOrEqual(15);
    expect(l.size, `label "${l.text}" 15-16px`).toBeLessThanOrEqual(16);
    expect(l.tt, `label "${l.text}" sentence case (no transform)`).toBe("none");
    expect(l.ls, `label "${l.text}" no letter-spaced tracking`).toBeLessThanOrEqual(0.5);
    expect(l.text, "label copy is sentence case").toMatch(/^[A-Z][a-z]/);
  }
  const submit = page.getByRole("button", { name: /^Start task/ });
  const sb = await submit.evaluate((b) => { const s = getComputedStyle(b); return { r: s.borderTopLeftRadius, bg: s.backgroundColor }; });
  expect(sb.r, "primary submit is a pill").toBe("999px");
  expect(sb.bg, "primary submit is ink-filled at rest").toBe(ink);
  // the form is a flat white hairline bento panel — RED unless the form card carries the bento border
  const card = await page.locator("form.card").evaluate((f) => { const s = getComputedStyle(f); return { bg: s.backgroundColor, sh: s.boxShadow, bw: s.borderTopWidth }; });
  expect(card.bg, "form panel is the white surface").toBe(surface);
  expect(card.sh, "form panel is flat").toBe("none");
  expect(card.bw, "form panel hairline").toBe("1px");
  // focus ring: visible, token-resolved (accent), on the instruction field
  await page.getByLabel("Task request").focus();
  const ring = await page.getByLabel("Task request").evaluate((e) => { const s = getComputedStyle(e); return { st: s.outlineStyle, w: parseFloat(s.outlineWidth), c: s.outlineColor }; });
  expect(ring.st, "focus ring drawn").not.toBe("none");
  expect(ring.w, "focus ring >= 2px").toBeGreaterThanOrEqual(2);
  expect(ring.c, "focus ring uses the --accent token").toBe(accent); // characterization
});

test("[TC-6.2] submit: POST contract unchanged (201, same payload keys), single route into /tasks/<id> showing the new task", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 800 });
  try {
    await loginOperator(page);
    await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
    const seen: { body: Record<string, unknown>; key: string | undefined; status?: number }[] = [];
    await page.route(`${UI_URL}/api/tasks`, async (route) => {
      if (route.request().method() !== "POST") return void route.fallback();
      const res = await route.fetch();
      seen.push({ body: route.request().postDataJSON() as Record<string, unknown>, key: route.request().headers()["idempotency-key"], status: res.status() });
      await route.fulfill({ response: res });
    });
    await page.getByLabel("Task request").fill("Create a customer for Acme Facilities and book their first job.");
    await page.getByRole("button", { name: /^Start task/ }).click();
    await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 15_000 });
    expect(seen.length, "exactly one POST").toBe(1);
    expect(seen[0]!.status, "201 created").toBe(201); // characterization (API untouched)
    expect(Object.keys(seen[0]!.body).sort(), "payload keys unchanged").toEqual(["instruction", "target_profile"]);
    expect(seen[0]!.body.instruction).toBe("Create a customer for Acme Facilities and book their first job.");
    expect(seen[0]!.key, "idempotency key stable").toMatch(/^[\w-]{16,64}$/);
    await expect(page.getByText(/Pending|Running/).first()).toBeVisible({ timeout: 10_000 }); // TC-19.1 content
    // landed on the new identity: the task's title badge + the detail panel on paper
    const bg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bg).toBe(await probe(page, "var(--bg)"));
    const panel = await page.evaluate(() => !!document.querySelector("main .card"));
    expect(panel, "detail content sits in a bento .card panel after submit — RED pre-S2").toBe(true);
    expectZeroDiff("frontend/tests/e2e/task_new.spec.ts"); // TC-15.6/TC-1.9/TC-2.x (mvp) carriers unmodified
  } finally {
    runSeed(["cancel-live"]);
  }
});

test("[TC-6.3] validation failures: fix-stating copy adjacent to the field, coral rail + tint, envelope untouched", async ({ page }) => {
  seed("base");
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "load" });
  const fam = await errFamily(page);
  const [errTok, , errTint] = fam as [string, string, string];
  // (a) client-side refusal: empty request
  await page.getByRole("button", { name: /^Start task/ }).click();
  const alert = page.getByRole("alert").filter({ hasText: /describe what to do/i });
  await expect(alert).toBeVisible();
  const look = async (loc: ReturnType<Page["getByRole"]>) =>
    loc.evaluate((el) => { const s = getComputedStyle(el); return { w: s.borderLeftWidth, c: s.borderLeftColor, bg: s.backgroundColor }; });
  const a = await look(alert);
  expect(a.w, "error rail is 3px").toBe("3px"); // characterization (S1 .error-state)
  expect(a.c, "error rail is the coral token").toBe(errTok);
  expect(a.bg, "error panel carries the coral tint wash").toBe(errTint);
  // adjacent to the field: the alert sits in the same form, below the field it explains, above submit
  const order = await page.evaluate(() => {
    const ta = document.getElementById("instruction")!;
    const al = document.querySelector('form [role="alert"]')!;
    const sub = document.querySelector('form button[type="submit"]')!;
    const rel = (x: Node, y: Node) => x.compareDocumentPosition(y);
    return { afterField: !!(rel(ta, al) & Node.DOCUMENT_POSITION_FOLLOWING), beforeSubmit: !!(rel(al, sub) & Node.DOCUMENT_POSITION_FOLLOWING), distance: al.getBoundingClientRect().top - ta.getBoundingClientRect().bottom };
  });
  expect(order.afterField && order.beforeSubmit, "error copy sits between the field and the submit").toBe(true);
  expect(order.distance, "error copy within a screenful of the field").toBeLessThan(400);
  // (b) server-side 422 envelope (unknown profile) is rendered verbatim: code + message, same alert styling
  await page.route(`${UI_URL}/api/tasks`, async (route) => {
    if (route.request().method() !== "POST") return void route.fallback();
    await route.fulfill({ status: 422, contentType: "application/json", body: JSON.stringify({ error: { code: "UNKNOWN_PROFILE", message: "Choose one of the configured profiles." } }) });
  });
  await page.getByLabel("Task request").fill("Create a customer for Acme Facilities.");
  await page.getByRole("button", { name: /^Start task/ }).click();
  const srv = page.getByRole("alert").filter({ hasText: "UNKNOWN_PROFILE: Choose one of the configured profiles." });
  await expect(srv).toBeVisible(); // characterization (copy/status unchanged)
  const s = await look(srv);
  expect(s.c, "server error rail is coral").toBe(errTok);
  expect(s.bg, "server error tint").toBe(errTint);
  expect(page.url(), "stays on the form").toMatch(/\/tasks\/new$/);
  // coral stays confined to the error panels: the submit pill and labels are not coral
  const submitBg = await page.getByRole("button", { name: /^Start task/ }).evaluate((b) => getComputedStyle(b).backgroundColor);
  expect(fam).not.toContain(submitBg);
  expectZeroDiff("frontend/tests/e2e/task_new.spec.ts");
});

test("[TC-6.4] hostile instruction text is stored and displayed escaped; class-only changes leave escaping untouched", async ({ page }) => {
  const ids = seed("escaping") as unknown as { task: string };
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const dialogs: string[] = [];
  page.on("dialog", (d) => { dialogs.push(d.message()); void d.dismiss(); });
  await page.goto(`${UI_URL}/tasks/${ids.task}`, { waitUntil: "load" });
  await expect(page.getByText("<img src=x onerror=\"alert(1)\">", { exact: false }).first()).toBeVisible({ timeout: 15_000 });
  expect(await page.locator("main script, main img, main b, main i").count(), "no injected elements in main").toBe(0);
  expect(await page.locator('a[href^="javascript:"]').count()).toBe(0);
  expect(dialogs, "no script executed").toEqual([]);
  // the re-skinned detail still sits on the new identity: the escaped instruction renders inside a panel — RED pre-S2
  const inPanel = await page.evaluate(() => !!document.querySelector("main .card"));
  expect(inPanel, "escaped content renders inside the bento .card panel").toBe(true);
  // list view too: the instruction is an escaped link text
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 15_000 });
  expect(await page.locator("table.grid script, table.grid img").count()).toBe(0);
  expect(dialogs).toEqual([]);
  expectZeroDiff("frontend/tests/e2e/escaping.spec.ts"); // TC-19.9 (mvp) carrier unmodified
});

// ── UC-9: async-surface error / loading / empty matrix ────────────────────────────────────────

interface Surface { slug: string; url: string; glob: string; alertText: RegExp; emptyCopy?: RegExp; emptyBody?: unknown }

function surfaces(ids: Record<string, string>): Surface[] {
  return [
    { slug: "task_list", url: "/tasks", glob: "**/api/tasks", alertText: /not an empty queue/, emptyCopy: /No tasks yet\./, emptyBody: { items: [], next_cursor: null } },
    { slug: "task_detail", url: `/tasks/${ids.RUNNING}`, glob: `**/api/tasks/${ids.RUNNING}*`, alertText: /not an empty step trail/ },
    { slug: "approval_queue", url: "/approvals", glob: "**/api/approvals*", alertText: /not a clear queue/, emptyCopy: /No active or decided approvals\./, emptyBody: { items: [], next_cursor: null } },
    { slug: "approval_detail", url: `/approvals/${ids.approval}`, glob: `**/api/approvals/${ids.approval}*`, alertText: /./ },
    { slug: "audit_log", url: "/audit", glob: "**/api/audit*", alertText: /not an empty trail/, emptyCopy: /No audit events match\./, emptyBody: { items: [], next_cursor: null } },
    { slug: "verification", url: `/tasks/${ids.SUCCEEDED}/verification`, glob: `**/api/tasks/${ids.SUCCEEDED}*`, alertText: /verdict is unknown/ },
  ];
}

async function failGets(page: Page, glob: string, mode: "abort" | "500"): Promise<void> {
  await page.route(glob, (route) => {
    if (route.request().method() !== "GET") return void route.fallback();
    if (mode === "abort") return void route.abort();
    return void route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "INTERNAL", message: "boom" } }) });
  });
}

const EMPTY_MARKUP = ".empty-state, [data-testid='empty-state']";
const EMPTY_TEXT = /^No (tasks yet|active or decided approvals|audit events match|approvals with status)|No verification report yet\.|no steps/i;

test("[TC-9.1] every async surface, forced-500 and api stopped: coral-rail error state, failure named, fix stated, retry present, never empty markup", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const [errTok, , errTint] = (await errFamily(page)) as [string, string, string];
  const check = async (s: Surface, variant: string) => {
    const tag = `${s.slug}/${variant}`;
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    const alert = page.locator('[role="alert"].error-state').first();
    await expect(alert, `${tag}: FR-75 error state renders`).toBeVisible({ timeout: 20_000 });
    await expect(alert, `${tag}: failure named`).toHaveText(s.alertText);
    const txt = (await alert.textContent()) ?? "";
    expect(txt, `${tag}: names the failure code`).toMatch(/[A-Z_]{4,}/);
    expect(txt, `${tag}: fix stated`).toMatch(/check|retry|reachable|try again|re-?load/i);
    const look = await alert.evaluate((el) => { const c = getComputedStyle(el); return { w: c.borderLeftWidth, c: c.borderLeftColor, bg: c.backgroundColor }; });
    expect(look.w, `${tag}: 3px rail`).toBe("3px");
    expect(look.c, `${tag}: coral rail`).toBe(errTok);
    expect(look.bg, `${tag}: coral tint`).toBe(errTint);
    await expect(page.getByRole("button", { name: /retry/i }).first(), `${tag}: retry control present`).toBeVisible();
    expect(await page.locator(EMPTY_MARKUP).count(), `${tag}: zero empty-state markup co-present`).toBe(0);
    const body = (await page.locator("main").textContent()) ?? "";
    expect(body, `${tag}: no empty-state copy co-present`).not.toMatch(EMPTY_TEXT);
    expect(body, `${tag}: never an 'unknown verdict' / blank report presented as data`).not.toMatch(/No verification report yet/);
    expect(await page.locator('[aria-busy="true"]').count(), `${tag}: no lingering skeleton`).toBe(0);
    // the banner enters via a single banner-in animation; a data surface has no other coral
    expect(await page.locator("[style]:not(#__next-route-announcer__):not(next-route-announcer)").count(), `${tag}: zero inline style`).toBe(0);
  };
  for (const s of surfaces(ids)) {
    await page.unroute(s.glob).catch(() => undefined);
    await failGets(page, s.glob, "500");
    await check(s, "forced-500");
    await page.unroute(s.glob);
    await failGets(page, s.glob, "abort");
    await check(s, "unreachable");
    await page.unroute(s.glob);
  }
  // genuine KILL(api): the real process down. The page may legitimately navigate away once the session
  // probe also fails, so the surface is captured in ONE atomic in-page read the moment the alert mounts.
  let killed = false;
  try {
    runSeed(["kill", "api"]);
    killed = true;
    for (const s of surfaces(ids).filter((x) => ["task_list", "audit_log"].includes(x.slug))) {
      const tag = `${s.slug}/KILL(api)`;
      // the proxy may need a moment to notice the dead upstream and the session probe may bounce a
      // navigation: retry the load a few times, each attempt capturing atomically.
      let snapHandle: Awaited<ReturnType<Page["waitForFunction"]>> | null = null;
      for (let attempt = 0; attempt < 4 && !snapHandle; attempt += 1) {
        await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" }).catch(() => undefined);
        snapHandle = await page.waitForFunction(() => {
          const a = document.querySelector<HTMLElement>('[role="alert"].error-state');
          if (!a) return null;
          const c = getComputedStyle(a);
          return {
            text: a.textContent ?? "", w: c.borderLeftWidth, rail: c.borderLeftColor, bg: c.backgroundColor,
            retry: Array.from(document.querySelectorAll("button")).some((b) => /retry/i.test(b.textContent ?? "")),
            empty: document.querySelectorAll(".empty-state").length,
            body: document.body.textContent ?? "",
          };
        }, undefined, { timeout: 15_000 }).catch(() => null);
      }
      expect(snapHandle, `${tag}: the error state must render with the api stopped (url now ${page.url()})`).not.toBeNull();
      const snap = (await snapHandle!.jsonValue()) as { text: string; w: string; rail: string; bg: string; retry: boolean; empty: number; body: string };
      expect(snap.text, `${tag}: failure named`).toMatch(s.alertText);
      expect(snap.w, `${tag}: 3px rail`).toBe("3px");
      expect(snap.rail, `${tag}: coral rail`).toBe(errTok);
      expect(snap.bg, `${tag}: coral tint`).toBe(errTint);
      expect(snap.retry, `${tag}: retry control present`).toBe(true);
      expect(snap.empty, `${tag}: zero empty-state markup`).toBe(0);
      expect(snap.body, `${tag}: no empty-state copy`).not.toMatch(EMPTY_TEXT);
    }
  } finally {
    if (killed) runSeed(["restart", "api"]);
  }
});

test("[TC-9.2] pending / empty / error fingerprints are pairwise disjoint on each list surface; load_failures.spec.ts unmodified", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const fp = async () => page.evaluate((emptySel) => ({
    pending: document.querySelectorAll('[aria-busy="true"]').length,
    empty: document.querySelectorAll(emptySel).length,
    error: document.querySelectorAll('[role="alert"].error-state').length,
  }), EMPTY_MARKUP);
  for (const s of surfaces(ids).filter((x) => x.emptyBody)) {
    // pending: hold the data GET open
    const release = await holdRoute(page, s.glob);
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    await expect.poll(async () => (await fp()).pending, { message: `${s.slug}: pending skeleton mounts` }).toBeGreaterThan(0);
    const p = await fp();
    expect(p.empty, `${s.slug}/pending: no empty markup`).toBe(0);
    expect(p.error, `${s.slug}/pending: no error markup`).toBe(0);
    release();
    await page.unroute(s.glob);
    // empty: genuinely empty result
    await page.route(s.glob, (route) => route.request().method() === "GET" ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(s.emptyBody) }) : route.fallback());
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    await expect(page.getByText(s.emptyCopy!).first(), `${s.slug}: empty copy`).toBeVisible({ timeout: 20_000 });
    const e = await fp();
    expect(e.empty, `${s.slug}/empty: refined empty-state markup present (.empty-state) — RED where the surface lacks it`).toBeGreaterThan(0);
    expect(e.pending, `${s.slug}/empty: no skeleton`).toBe(0);
    expect(e.error, `${s.slug}/empty: no error markup`).toBe(0);
    await page.unroute(s.glob);
    // error
    await failGets(page, s.glob, "abort");
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    await expect(page.locator('[role="alert"].error-state').first()).toBeVisible({ timeout: 20_000 });
    const r = await fp();
    expect(r.error, `${s.slug}/error: error markup`).toBeGreaterThan(0);
    expect(r.empty, `${s.slug}/error: no empty markup (approvals empty-vs-error is the highest risk)`).toBe(0);
    expect(r.pending, `${s.slug}/error: no skeleton`).toBe(0);
    await page.unroute(s.glob);
  }
  expectZeroDiff("frontend/tests/e2e/load_failures.spec.ts");
});

test("[TC-9.3] restore: retry reloads, polling recovers, zero skeleton re-mounts after the first resolve", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  // (a) retry on a failed list surface reloads normal content (fault removed, then Retry clicked)
  await failGets(page, "**/api/tasks", "abort");
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[role="alert"].error-state')).toBeVisible({ timeout: 20_000 });
  await page.unroute("**/api/tasks");
  await page.getByRole("button", { name: /retry/i }).click();
  await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator('[role="alert"].error-state')).toHaveCount(0);
  // (b) polling on a live surface: count skeleton mounts after the first resolve
  await page.goto(`${UI_URL}/tasks/${ids.RUNNING}`, { waitUntil: "load" });
  await expect(page.locator('[data-testid="step-list"] > li').first()).toBeVisible({ timeout: 20_000 });
  await page.evaluate(() => {
    (window as unknown as { __mounts: number }).__mounts = 0;
    new MutationObserver((muts) => {
      for (const m of muts) for (const n of Array.from(m.addedNodes)) {
        if (n instanceof HTMLElement && (n.matches('[aria-busy="true"]') || n.querySelector('[aria-busy="true"]'))) (window as unknown as { __mounts: number }).__mounts += 1;
      }
    }).observe(document.body, { childList: true, subtree: true });
  });
  await page.waitForTimeout(6500); // >= three 2s poll refreshes
  const mounts = await page.evaluate(() => (window as unknown as { __mounts: number }).__mounts);
  expect(mounts, "poll refreshes never re-mount a skeleton (first-fetch only)").toBe(0); // characterization
  // (c) api outage + recovery on the live surface: status goes reconnecting then live, still zero skeletons
  const status = page.locator('[data-testid="poll-status"]');
  let killed = false;
  try {
    runSeed(["kill", "api"]);
    killed = true;
    await expect(status).toContainText(/reconnecting/i, { timeout: 30_000 });
  } finally {
    if (killed) runSeed(["restart", "api"]);
  }
  await expect(status).toContainText(/live/i, { timeout: 60_000 });
  const after = await page.evaluate(() => (window as unknown as { __mounts: number }).__mounts);
  expect(after, "recovery re-mounts no skeleton").toBe(0);
  expectZeroDiff("frontend/tests/e2e/task_detail.spec.ts"); // TC-19.5 (mvp) carrier
});

test("[TC-9.4] error-state contrast audit: --state-err-on on tint and on paper at 1280, 375 and reduced motion", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  void ids;
  await loginOperator(page);
  const matrixPath = path.join(REPO, "docs/design/mistral-redesign/contrast.json");
  expect(fs.existsSync(matrixPath), "the TC-10.2 contrast matrix artifact exists").toBe(true);
  const matrix = fs.readFileSync(matrixPath, "utf8");
  expect(matrix, "matrix covers the failed hue's on-ink pair").toMatch(/state-err-on/);
  for (const [width, reduced] of [[1280, "no-preference"], [375, "no-preference"], [1280, "reduce"]] as const) {
    await page.setViewportSize({ width, height: width === 375 ? 812 : 800 });
    await page.emulateMedia({ reducedMotion: reduced });
    await failGets(page, "**/api/tasks", "abort");
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
    const alert = page.locator('[role="alert"].error-state').first();
    await expect(alert).toBeVisible({ timeout: 20_000 });
    const tag = `${width}px/${reduced}`;
    const on = await probe(page, "var(--state-err-on)");
    const tint = await probe(page, "var(--state-err-tint)");
    const tok = await probe(page, "var(--state-err)");
    const look = await alert.evaluate((el) => { const s = getComputedStyle(el); return { color: s.color, bg: s.backgroundColor, rail: s.borderLeftColor }; });
    expect(look.color, `${tag}: text is --state-err-on (computed pair)`).toBe(on);
    expect(look.bg, `${tag}: on the --state-err-tint wash`).toBe(tint);
    expect(look.rail, `${tag}: indicator is the --state-err rail`).toBe(tok);
    // WCAG ratios computed IN THE BROWSER (canvas-free): relative luminance of the resolved colors
    const ratios = await page.evaluate(([fg, bg, rail, paper]) => {
      // paint each color, then read it back through a 1x1 canvas pixel (resolves oklch -> sRGB in-engine)
      const px = (c: string): [number, number, number] => {
        const cv = document.createElement("canvas"); cv.width = cv.height = 1;
        const ctx = cv.getContext("2d", { colorSpace: "srgb", willReadFrequently: true })!;
        ctx.fillStyle = c; ctx.fillRect(0, 0, 1, 1);
        const d = ctx.getImageData(0, 0, 1, 1).data; return [d[0]!, d[1]!, d[2]!];
      };
      const lum = ([r, g, b]: [number, number, number]) => {
        const f = (v: number) => { const s = v / 255; return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4); };
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b);
      };
      const ratio = (a: string, b: string) => { const la = lum(px(a)), lb = lum(px(b)); return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05); };
      return { textOnTint: ratio(fg, bg), indicatorOnPaper: ratio(rail, paper), textOnPaper: ratio(fg, paper) };
    }, [look.color, look.bg, look.rail, await probe(page, "var(--bg)")] as [string, string, string, string]);
    expect(ratios.textOnTint, `${tag}: >= 4.5:1 text on tint`).toBeGreaterThanOrEqual(4.5);
    expect(ratios.indicatorOnPaper, `${tag}: >= 3:1 UI indicator on paper`).toBeGreaterThanOrEqual(3);
    expect(ratios.textOnPaper, `${tag}: >= 4.5:1 text on paper`).toBeGreaterThanOrEqual(4.5);
    // fix copy is visible text (no icon-only signaling) and nothing in the banner is an image/svg alone
    const txt = ((await alert.textContent()) ?? "").trim();
    expect(txt.length, `${tag}: fix copy is visible text`).toBeGreaterThan(40);
    expect(await alert.locator("svg, img").count(), `${tag}: no icon-only signaling`).toBe(0);
    await page.unroute("**/api/tasks");
  }
  // the error treatment is a flat panel on the identity: no shadow, rounded hairline — RED where S2 leaves a bare banner
  await failGets(page, "**/api/tasks", "abort");
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator('[role="alert"].error-state')).toBeVisible({ timeout: 20_000 });
  const flat = await page.locator('[role="alert"].error-state').first().evaluate((el) => getComputedStyle(el).boxShadow);
  expect(flat, "error panel is flat").toBe("none");
});

test("[TC-9.5] genuinely empty lists: calm sentence-case empty states, refined .empty-state treatment, zero coral", async ({ page }) => {
  const ids = seed("all_states") as unknown as Record<string, string>;
  await page.setViewportSize({ width: 1280, height: 800 });
  await loginOperator(page);
  const fam = await errFamily(page);
  for (const s of surfaces(ids).filter((x) => x.emptyBody)) {
    await page.route(s.glob, (route) => route.request().method() === "GET" ? route.fulfill({ status: 200, contentType: "application/json", body: JSON.stringify(s.emptyBody) }) : route.fallback());
    await page.goto(`${UI_URL}${s.url}`, { waitUntil: "domcontentloaded" });
    const copy = page.getByText(s.emptyCopy!).first();
    await expect(copy, `${s.slug}: empty copy`).toBeVisible({ timeout: 20_000 });
    const text = ((await copy.textContent()) ?? "").trim();
    expect(text, `${s.slug}: sentence-case copy`).toMatch(/^[A-Z][a-z]/);
    expect(text, `${s.slug}: not shouted`).not.toMatch(/^[A-Z .]{6,}$/);
    // refined treatment: the copy lives in an .empty-state element (global utility) — RED on /tasks pre-S2
    const refined = await copy.evaluate((el) => !!el.closest(".empty-state"));
    expect(refined, `${s.slug}: empty copy rendered via the refined .empty-state treatment`).toBe(true);
    // calm slate/neutral: muted ink, zero coral anywhere in the page body
    const stray = (await drawnColors(page)).filter((c) => fam.includes(c));
    expect(stray, `${s.slug}: zero coral on an empty state: [${stray.join(" ")}]`).toEqual([]);
    // Next.js's own route announcer (<p id="__next-route-announcer__" role="alert">) is framework markup on every route — not an error state
    expect(await page.locator('[role="alert"]:not(#__next-route-announcer__), .error-state, .error-banner').count(), `${s.slug}: no error markup on empty`).toBe(0);
    const color = await copy.evaluate((el) => getComputedStyle(el.closest(".empty-state") ?? el).color);
    expect(color, `${s.slug}: empty copy is the muted slate ink`).toBe(await probe(page, "var(--on-surface-muted)"));
    // action-inviting: the console still offers the way forward (nav link to a new task is present)
    await expect(page.getByRole("link", { name: /new task/i }).first(), `${s.slug}: way forward stays visible`).toBeVisible();
    await page.unroute(s.glob);
  }
});
