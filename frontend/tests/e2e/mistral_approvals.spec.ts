// mistral-redesign Slice 3 — approval gate surfaces at the paper/mistral identity: queue, card, detail
// (QA TC-4.1 .. TC-4.11, UC-4) plus the SECURITY pre-review conditions (verdict PASS-WITH-CONDITIONS)
// for the declared-sensitive glob frontend/src/app/approvals/**.
//
// Serialization doctrine (same as mistral_identity.spec.ts / mistral_tasks.spec.ts): every color
// expectation is resolved IN THE BROWSER — a throwaway span paints var(--token) and the computed
// serialization is compared as a raw string against the element's computed value.
//
// Red discipline: assertions are either S3 new-identity facts (RED against the pre-S3 markup/CSS) or
// carry a `// characterization:` comment (a carry-forward already true at the slice-2 base, guarding
// the class-level-only contract of FR-90 and the DB-guarded decision path).
//
// S3 new-identity contract asserted here (RED pre-S3):
//   (a) Approve is the ink-filled PRIMARY pill, Reject the outlined pill; both >= 40px tall touch targets;
//   (b) the focus ring on the decision pills is state-tinted (the card's tone family), not the accent;
//   (c) the queue status filter is a pill control;
//   (d) the long-value expander reveal transitions with --duration-base only, instant under reduced motion.
import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { loginOperator, loginAuditor, runSeed, seed, REPO, UI_URL } from "./helpers/login";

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

function gitDiffStatus(file: string): number {
  try {
    execFileSync("git", ["diff", BASE, "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
    return 0;
  } catch (err) {
    return (err as { status?: number }).status ?? -1;
  }
}

function expectZeroDiff(file: string): void {
  expect(gitDiffStatus(file), `${file} must be byte-identical to the mistral base ${BASE} (suite-ref / security-frozen)`).toBe(0);
}

/** Static markup contract: ids/roles/names/test-ids/aria/href literals and JSX text must be identical
 *  to the base — S3 is class-level only (FR-90), so this multiset may not change. */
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

/** Remove every className attribute (string, expression or template) and collapse whitespace: what
 *  remains is everything the security condition forbids S3 to change. */
function stripClassNames(src: string): string {
  return src
    .replace(/\s*className=(?:"[^"]*"|\{`[^`]*`\}|\{[^{}]*\})/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

async function setWidth(page: Page, w: number): Promise<void> {
  await page.setViewportSize({ width: w, height: 800 });
}

async function gotoApproval(page: Page, id: string): Promise<void> {
  await page.goto(`${UI_URL}/approvals/${id}`, { waitUntil: "load" });
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible({ timeout: 15_000 });
}

interface Ids { approval: string; hash: string; task: string }

// ── static security / suite-ref guards ────────────────────────────────────────────────────────

test("[TC-4.5] security-frozen files are byte-identical to the base (approvals.py, policy.py, api/csrf/session libs, ValueCell)", async () => {
  // characterization: S3 is presentation-only; the DB-guarded decision path and the credential/CSRF
  // plumbing must not move (TC-11.4 owner proves it repo-wide; this is the slice-local pin).
  for (const f of [
    "backend/src/browserpilot/api/routers/approvals.py",
    "backend/src/browserpilot/domain/policy.py",
    "frontend/src/lib/api.ts",
    "frontend/src/lib/csrf.ts",
    "frontend/src/lib/session.ts",
    "frontend/src/components/ValueCell.tsx",
  ]) {
    expectZeroDiff(f);
  }
});

test("[TC-4.2] ApprovalCard.tsx diff vs base touches only className values; page markup contracts intact", async () => {
  const rel = "frontend/src/components/ApprovalCard.tsx";
  // characterization: the security pre-review condition (1) — every non-className token is frozen
  expect(stripClassNames(nowSource(rel)), `${rel}: only className values may change vs ${BASE}`).toBe(stripClassNames(baseSource(rel)));
  expectMarkupContractIntact(rel);
  expectMarkupContractIntact("frontend/src/app/approvals/page.tsx");
  expectMarkupContractIntact("frontend/src/app/approvals/[id]/page.tsx");
  // the tabIndex scroll-region wrappers (Condition 9) are still literally present, and none positive
  const src = nowSource(rel);
  expect([...src.matchAll(/tabIndex=\{0\}/g)].length, "two keyboard scroll-region wrappers").toBe(2);
  expect(src).not.toMatch(/tabIndex=\{[1-9]/);
});

test("[TC-4.1] suite-ref: mvp approval_queue.spec.ts (TC-20.1 .. TC-20.14) runs UNMODIFIED", async () => {
  // characterization: zero diffs on the mvp spec that carries TC-20.x, plus the leg specs this slice
  // runs that S1 did not re-anchor
  for (const f of [
    "frontend/tests/e2e/approval_queue.spec.ts",
    "frontend/tests/e2e/load_failures.spec.ts",
    "frontend/tests/e2e/a11y.spec.ts",
    "frontend/tests/e2e/modernization_approvals.spec.ts",
  ]) {
    expectZeroDiff(f);
  }
});

// ── TC-4.1: queue reads as one state panel ────────────────────────────────────────────────────

test("[TC-4.1] queue rows carry rails per the role law (pending amber, approved azure, rejected coral, expired/cancelled slate) and badges on family tints", async ({ page }) => {
  seed("approval_history");
  await setWidth(page, 1280);
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr.rail").first()).toBeVisible({ timeout: 15_000 });
  const want: Record<string, string> = {
    Approved: await probe(page, "var(--state-info)"),
    Rejected: await probe(page, "var(--state-err)"),
    Expired: await probe(page, "var(--state-neutral)"),
    Cancelled: await probe(page, "var(--state-neutral)"),
  };
  const tints: Record<string, [string, string]> = {
    Approved: [await probe(page, "var(--state-info-tint)"), await probe(page, "var(--state-info-on)")],
    Rejected: [await probe(page, "var(--state-err-tint)"), await probe(page, "var(--state-err-on)")],
  };
  const rows = await page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>("table.grid tbody tr.rail")).map((tr) => {
      const td = tr.querySelector("td")!;
      const badge = tr.querySelector<HTMLElement>(".badge")!;
      return {
        label: badge.textContent!.trim(),
        w: getComputedStyle(td).borderLeftWidth,
        c: getComputedStyle(td).borderLeftColor,
        bbg: getComputedStyle(badge).backgroundColor,
        bfg: getComputedStyle(badge).color,
      };
    }),
  );
  expect(rows.length).toBeGreaterThanOrEqual(4);
  for (const r of rows) {
    expect(r.w, `${r.label}: 3px status rail`).toBe("3px"); // characterization
    expect(r.c, `${r.label}: rail color is the role-law token`).toBe(want[r.label]);
    const t = tints[r.label];
    if (t) {
      expect(r.bbg, `${r.label}: badge on the family tint`).toBe(t[0]);
      expect(r.bfg, `${r.label}: badge ink is the family -on partner`).toBe(t[1]);
    }
  }
  // the hairline bento region on the white surface, flat
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");
  const region = await page.evaluate(() => {
    const s = getComputedStyle(document.querySelector<HTMLElement>(".table-scroll")!);
    return { bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, shadow: s.boxShadow };
  });
  expect(region.bw).toBe("1px"); // characterization
  expect(region.bc).toBe(border); // characterization
  expect(region.bg).toBe(surface); // characterization
  expect(region.shadow).toBe("none"); // characterization
  expect(await page.evaluate(() => document.querySelectorAll("[style]:not(#__next-route-announcer__):not(next-route-announcer)").length), "zero [style] attributes").toBe(0);
});

test("[TC-4.1] pending queue rows are amber (warn) and show task, kind, status and expiry; the filter is a pill control", async ({ page }) => {
  seed("second_profile");
  await setWidth(page, 1280);
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  await expect(page.locator("table.grid tbody tr.rail")).toHaveCount(2, { timeout: 15_000 });
  const warn = await probe(page, "var(--state-warn)");
  const cells = await page.evaluate(() =>
    Array.from(document.querySelectorAll<HTMLElement>("table.grid tbody tr.rail")).map((tr) => ({
      c: getComputedStyle(tr.querySelector("td")!).borderLeftColor,
      cols: tr.querySelectorAll("td").length,
      kind: tr.querySelector("code.mono")?.textContent ?? "",
      badge: tr.querySelector(".badge")?.textContent ?? "",
    })),
  );
  for (const c of cells) {
    expect(c.c, "pending row rail is warn (amber) per the role law").toBe(warn); // characterization
    expect(c.cols).toBe(5); // characterization
    expect(c.kind.length).toBeGreaterThan(0);
    expect(c.badge).toBe("Pending");
  }
  const headers = await page.locator("table.grid thead th").allInnerTexts();
  expect(headers).toEqual(["Task", "Kind", "Status", "Requested", "Decided / Expires"]); // characterization
  // sentence case, no uppercase labels
  expect(await page.evaluate(() => getComputedStyle(document.querySelector("table.grid th")!).textTransform)).toBe("none"); // characterization

  // S3 NEW: the status filter is a pill control (fully rounded), not an 8px field
  const sel = await page.evaluate(() => {
    const el = document.querySelector<HTMLElement>("#status-filter")!;
    const s = getComputedStyle(el);
    return { r: parseFloat(s.borderTopLeftRadius), h: el.getBoundingClientRect().height };
  });
  expect(sel.r, "queue status filter: pill radius").toBeGreaterThanOrEqual(sel.h / 2);
});

// ── TC-4.2: card DOM contract + pill echo on flat hairline panels ─────────────────────────────

test("[TC-4.2] card DOM contract intact; flat hairline panel; Approve is the ink-filled primary pill and Reject the outlined pill, both echoing the hash", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);

  // DOM contract (characterization)
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(ids.hash);
  await expect(page.locator("section.card.rail")).toHaveCount(1);
  expect(await page.locator('.table-scroll[tabindex="0"]').count(), "scroll-region wrapper(s) keep tabindex=0").toBeGreaterThanOrEqual(1);

  const ink = await probe(page, "var(--on-surface)");
  const onAccent = await probe(page, "var(--on-accent)");
  const surface = await probe(page, "var(--surface)");
  const border = await probe(page, "var(--border)");
  const card = await page.evaluate(() => {
    const s = getComputedStyle(document.querySelector("section.card")!);
    return { shadow: s.boxShadow, bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, radius: parseFloat(s.borderTopLeftRadius) };
  });
  expect(card.shadow, "flat card").toBe("none"); // characterization
  expect(card.bw).toBe("1px"); // characterization
  expect(card.bc).toBe(border); // characterization
  expect(card.bg).toBe(surface); // characterization
  expect(card.radius).toBeGreaterThanOrEqual(12); // characterization

  const btn = await page.evaluate(() => {
    const pick = (re: RegExp) => {
      const el = Array.from(document.querySelectorAll<HTMLButtonElement>("button")).find((b) => re.test(b.textContent ?? ""))!;
      const s = getComputedStyle(el);
      return { text: el.textContent!.replace(/\u00a0/g, " "), bg: s.backgroundColor, fg: s.color, bw: s.borderTopWidth, bc: s.borderTopColor, r: parseFloat(s.borderTopLeftRadius), h: el.getBoundingClientRect().height };
    };
    return { a: pick(/^Approve/), r: pick(/^Reject/) };
  });
  expect(btn.a.text).toBe(`Approve ${ids.hash.slice(0, 6)}`); // characterization: hash echo
  expect(btn.r.text).toBe(`Reject ${ids.hash.slice(0, 6)}`); // characterization
  for (const b of [btn.a, btn.r]) {
    expect(b.r, "decision control is a pill").toBeGreaterThanOrEqual(b.h / 2); // characterization (S1 global pill)
    expect(b.h, "decision pill is a >= 40px touch target").toBeGreaterThanOrEqual(40); // S3 NEW
  }
  // S3 NEW: primary / secondary pill hierarchy on the decision pair
  expect(btn.a.bg, "Approve: ink-filled primary pill").toBe(ink);
  expect(btn.a.fg, "Approve: on-accent ink on the fill").toBe(onAccent);
  expect(btn.r.bg, "Reject: outlined pill, no fill").toBe("rgba(0, 0, 0, 0)");
  expect(btn.r.bw, "Reject: 1px hairline ink outline").toBe("1px");
  expect(btn.r.bc, "Reject: ink outline").toBe(ink);
});

// ── SECURITY (2): hash strip fidelity and fit ─────────────────────────────────────────────────

for (const width of [375, 1280]) {
  test(`[TC-4.2] SECURITY hash-strip equals the API payload_hash and fits unclipped at ${width}px`, async ({ page }) => {
    const ids = seed("pending_approval") as unknown as Ids;
    await setWidth(page, width);
    await loginOperator(page);
    await gotoApproval(page, ids.approval);
    const api = (await (await page.request.get(`${UI_URL}/api/approvals/${ids.approval}`)).json()) as { payload_hash: string };
    const strip = await page.evaluate(() => {
      const el = document.querySelector<HTMLElement>('[data-testid="hash-strip"]')!;
      const s = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      return { text: el.textContent, sw: el.scrollWidth, cw: el.clientWidth, ellipsis: s.textOverflow, right: r.right, vw: window.innerWidth };
    });
    expect(strip.text, "rendered hash is byte-equal to the API payload_hash").toBe(api.payload_hash); // characterization
    expect(strip.text).toMatch(/^[0-9a-f]{64}$/);
    expect(strip.sw, "hash is never clipped (scrollWidth <= clientWidth)").toBeLessThanOrEqual(strip.cw);
    expect(strip.ellipsis, "no text-overflow ellipsis on the hash").not.toBe("ellipsis");
    expect(strip.right, "strip stays inside the viewport").toBeLessThanOrEqual(strip.vw);
  });
}

// ── SECURITY (3)/(4): decision buttons text, clipping, geometry, order ────────────────────────

for (const width of [375, 1280]) {
  test(`[TC-4.2] SECURITY decision buttons: echo text, unclipped, non-overlapping, visual order = DOM order at ${width}px`, async ({ page }) => {
    const ids = seed("pending_approval") as unknown as Ids;
    await setWidth(page, width);
    await loginOperator(page);
    await gotoApproval(page, ids.approval);
    const info = await page.evaluate(() => {
      const bs = Array.from(document.querySelectorAll<HTMLButtonElement>("section.card > p.row > button"));
      return bs.map((b) => {
        const r = b.getBoundingClientRect();
        return { text: (b.textContent ?? "").replace(/\u00a0/g, " "), sw: b.scrollWidth, cw: b.clientWidth, l: r.left, t: r.top, r: r.right, b: r.bottom };
      });
    });
    expect(info.length).toBe(2);
    expect(info[0]!.text).toMatch(/^Approve [0-9a-f]{6}$/);
    expect(info[1]!.text).toMatch(/^Reject [0-9a-f]{6}$/);
    for (const i of info) expect(i.sw, `"${i.text}" not clipped`).toBeLessThanOrEqual(i.cw);
    const [a, r] = info as [typeof info[0], typeof info[0]];
    const overlap = a!.l < r!.r && r!.l < a!.r && a!.t < r!.b && r!.t < a!.b;
    expect(overlap, "decision buttons' bounding boxes never overlap").toBe(false);
    // visual order equals DOM order: Approve first (left, or above when wrapped)
    expect(a!.t < r!.t || (Math.abs(a!.t - r!.t) < 1 && a!.l < r!.l), "Approve is visually first").toBe(true);
    // S3 NEW: even at 375px the pills are touch targets
    const h = await page.evaluate(() => Math.min(...Array.from(document.querySelectorAll<HTMLElement>("section.card > p.row > button")).map((b) => b.getBoundingClientRect().height)));
    expect(h, "decision pill >= 40px tall").toBeGreaterThanOrEqual(40);
  });
}

// ── TC-4.3: approve path amber -> azure through the unchanged guarded decision ────────────────

test("[TC-4.3] approve: presentation moves amber to azure, request carries exactly the displayed hash, task resumes", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const warn = await probe(page, "var(--state-warn)");
  const info = await probe(page, "var(--state-info)");
  const rail = () => page.evaluate(() => getComputedStyle(document.querySelector("section.card")!).borderLeftColor);
  expect(await rail(), "pending card rail is amber").toBe(warn); // characterization
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: /^Approve/ }).click();
  const body = (await req).postDataJSON() as { payload_hash: string; decision: string };
  expect(body).toEqual({ decision: "approve", payload_hash: ids.hash }); // characterization: byte-identical contract
  await expect(page.locator("section.card .badge")).toHaveText("Approved");
  expect(await rail(), "approved card rail is azure (info)").toBe(info);
  expect(await page.locator("section.card").getAttribute("class")).toContain("rail-info");
  // task resumes within polling latency; the decision buttons are now inert
  await expect
    .poll(async () => ((await (await page.request.get(`${UI_URL}/api/tasks/${ids.task}`)).json()) as { status: string }).status, { timeout: 15_000 })
    .toBe("RUNNING");
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeDisabled();
  expect(await page.evaluate(() => document.querySelectorAll("[style]:not(#__next-route-announcer__):not(next-route-announcer)").length)).toBe(0);
});

// ── TC-4.4: reject ────────────────────────────────────────────────────────────────────────────

test("[TC-4.4] reject: card and queue row move to coral with the same Rejected presentation", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const err = await probe(page, "var(--state-err)");
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.getByRole("button", { name: /^Reject/ }).click();
  expect(((await req).postDataJSON() as { decision: string }).decision).toBe("reject"); // characterization
  await expect(page.locator("section.card .badge")).toHaveText("Rejected");
  expect(await page.evaluate(() => getComputedStyle(document.querySelector("section.card")!).borderLeftColor)).toBe(err); // characterization
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  const rowRail = await page.locator("table.grid tbody tr.rail").first().locator("td").first().evaluate((td) => getComputedStyle(td).borderLeftColor);
  expect(rowRail, "queue row is coral").toBe(err); // characterization
  await expect(page.locator("table.grid tbody tr.rail .badge").first()).toHaveText("Rejected");
});

// ── TC-4.5: auditor ───────────────────────────────────────────────────────────────────────────

test("[TC-4.5] auditor: queue has zero controls and the card carries no decision controls", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginAuditor(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  await expect(page.getByText("Create an invoice for Beta Heating Ltd.")).toBeVisible({ timeout: 15_000 });
  expect(await page.locator("button").count(), "queue: zero buttons").toBe(0); // characterization
  expect(await page.locator("form").count()).toBe(0); // characterization
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "load" });
  await expect(page.locator('[data-testid="hash-strip"]')).toBeVisible({ timeout: 15_000 });
  expect(await page.getByRole("button", { name: /^(Approve|Reject)/ }).count(), "card: no decision controls").toBe(0); // characterization
  // the card still wears the amber rail on paper
  const warn = await probe(page, "var(--state-warn)");
  expect(await page.evaluate(() => getComputedStyle(document.querySelector("section.card")!).borderLeftColor)).toBe(warn); // characterization
});

// ── TC-4.6: keyboard-only decision ────────────────────────────────────────────────────────────

test("[TC-4.6] keyboard: Tab order unchanged (task link, scroll regions, Approve, Reject, then nav), state-tinted focus ring, Enter echoes the hash", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await page.evaluate(() => (document.activeElement as HTMLElement | null)?.blur());
  await page.evaluate(() => window.scrollTo(0, 0));
  // no positive tabindex anywhere (a positive value would silently reorder the traversal)
  expect(await page.evaluate(() => Array.from(document.querySelectorAll("[tabindex]")).filter((e) => Number(e.getAttribute("tabindex")) > 0).length)).toBe(0); // characterization

  const warnFamily = [await probe(page, "var(--state-warn)"), await probe(page, "var(--state-warn-on)")];
  const stops: { label: string; style: string; width: number; color: string }[] = [];
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press("Tab");
    const s = await page.evaluate(() => {
      const el = document.activeElement as HTMLElement | null;
      if (!el || el === document.body) return null;
      const cs = getComputedStyle(el);
      const label = el.tagName === "BUTTON" ? `button:${(el.textContent ?? "").replace(/\u00a0/g, " ")}`
        : el.tagName === "A" ? `a:${(el.textContent ?? "").trim()}`
        : el.classList.contains("table-scroll") ? "region" : `${el.tagName.toLowerCase()}`;
      return { label, style: cs.outlineStyle, width: parseFloat(cs.outlineWidth), color: cs.outlineColor };
    });
    if (!s) continue;
    stops.push(s);
    if (s.label.startsWith("button:Reject")) break;
  }
  const labels = stops.map((s) => s.label);
  const iApprove = labels.findIndex((l) => l.startsWith("button:Approve"));
  const iReject = labels.findIndex((l) => l.startsWith("button:Reject"));
  const iRegion = labels.indexOf("region");
  const iTask = labels.findIndex((l) => l === "a:open task");
  expect(iApprove, `Approve reachable by Tab; sequence=${labels.join(" > ")}`).toBeGreaterThanOrEqual(0);
  expect(iReject, "Reject immediately follows Approve").toBe(iApprove + 1); // characterization
  expect(iRegion, "scroll region precedes the decision pair").toBeGreaterThanOrEqual(0); // characterization
  expect(iRegion).toBeLessThan(iApprove); // characterization
  expect(iTask, "open-task link is first in the card").toBeGreaterThanOrEqual(0); // characterization
  expect(iTask).toBeLessThan(iRegion); // characterization
  // a visible ring at every stop (characterization), state-tinted on the decision pills (S3 NEW)
  for (const s of stops) {
    expect(s.style, `${s.label}: visible focus ring`).not.toBe("none");
    expect(s.width, `${s.label}: ring width`).toBeGreaterThan(0);
  }
  for (const s of [stops[iApprove]!, stops[iReject]!]) {
    expect(warnFamily, `${s.label}: focus ring is tinted with the card's state family (pending = amber)`).toContain(s.color);
  }

  // Enter on the focused Reject? No — walk back to Approve and activate it with the keyboard.
  await page.keyboard.press("Shift+Tab");
  const req = page.waitForRequest((r) => r.url().includes("/decision"));
  await page.keyboard.press("Enter");
  const body = (await req).postDataJSON() as { payload_hash: string; decision: string };
  expect(body).toEqual({ decision: "approve", payload_hash: ids.hash }); // characterization
  await expect(page.locator("section.card .badge")).toHaveText("Approved");
});

// ── TC-4.7: load failures never read as empty ─────────────────────────────────────────────────

test("[TC-4.7] queue and card load failures render the coral-rail error state with retry, never the empty state or a partial card", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  const err = await probe(page, "var(--state-err)");
  const fail = (route: import("@playwright/test").Route) =>
    route.request().method() === "GET"
      ? route.fulfill({ status: 500, contentType: "application/json", body: JSON.stringify({ error: { code: "INTERNAL", message: "boom" } }) })
      : route.fallback();

  await page.route(/\/api\/approvals\?/, fail);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  const qAlert = page.getByRole("alert").first();
  await expect(qAlert).toBeVisible({ timeout: 15_000 });
  await expect(qAlert).toContainText("not a clear queue");
  expect(await qAlert.evaluate((e) => ({ w: getComputedStyle(e).borderLeftWidth, c: getComputedStyle(e).borderLeftColor }))).toEqual({ w: "3px", c: err }); // characterization
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  expect(await page.locator(".empty-state").count(), "error and empty are mutually exclusive").toBe(0);
  expect(await page.locator("table.grid").count()).toBe(0);
  await page.unroute(/\/api\/approvals\?/, fail);

  await page.route(new RegExp(`/api/approvals/${ids.approval}$`), fail);
  await page.goto(`${UI_URL}/approvals/${ids.approval}`, { waitUntil: "load" });
  const cAlert = page.getByRole("alert").first();
  await expect(cAlert).toBeVisible({ timeout: 15_000 });
  await expect(cAlert).toContainText("could not load this approval");
  expect(await cAlert.evaluate((e) => ({ w: getComputedStyle(e).borderLeftWidth, c: getComputedStyle(e).borderLeftColor }))).toEqual({ w: "3px", c: err }); // characterization
  await expect(page.getByRole("button", { name: "Retry" })).toBeVisible();
  expect(await page.locator('[data-testid="hash-strip"]').count(), "no card with missing fields").toBe(0);
  expect(await page.getByRole("button", { name: /^(Approve|Reject)/ }).count()).toBe(0);
});

// ── TC-4.8: expired / cancelled / stale-hash presentations ────────────────────────────────────

test("[TC-4.8] expired and cancelled cards map to slate with controls dropped; a stale-hash 409 keeps the card decidable with a coral error", async ({ page }) => {
  const hist = seed("approval_history") as unknown as { expired: { approval: string }; cancelled: { approval: string } };
  await setWidth(page, 1280);
  await loginOperator(page);
  const slate = await probe(page, "var(--state-neutral)");
  for (const [key, copy] of [["expired", "approval expired before a decision was recorded."], ["cancelled", "This approval was cancelled with its task."]] as const) {
    await gotoApproval(page, hist[key].approval);
    await expect(page.getByText(copy)).toBeVisible();
    expect(await page.evaluate(() => getComputedStyle(document.querySelector("section.card")!).borderLeftColor), `${key}: slate rail`).toBe(slate); // characterization
    await expect(page.locator("section.card .badge")).toHaveText(key === "expired" ? "Expired" : "Cancelled");
    for (const b of await page.locator("section.card > p.row > button").all()) await expect(b).toBeDisabled(); // characterization
  }
  // stale hash -> 409 refusal; presentation is refresh-without-failing
  const ids = seed("pending_approval") as unknown as Ids;
  await gotoApproval(page, ids.approval);
  await page.route(`${UI_URL}/api/approvals/*/decision`, async (route) => {
    const body = route.request().postDataJSON() as Record<string, unknown>;
    body.payload_hash = "f".repeat(64);
    await route.continue({ postData: JSON.stringify(body) });
  });
  await page.getByRole("button", { name: /^Approve/ }).click();
  const banner = page.locator("section.card .error-banner");
  await expect(banner).toContainText("APPROVAL_HASH_MISMATCH");
  const tint = await probe(page, "var(--state-err-tint)");
  expect(await banner.evaluate((e) => getComputedStyle(e).backgroundColor)).toBe(tint); // characterization
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeEnabled(); // characterization
});

// ── TC-4.9: empty queue copy ──────────────────────────────────────────────────────────────────

test("[TC-4.9] empty queue keeps its scope-aware copy, unfiltered and filtered, and never claims nothing is pending", async ({ page }) => {
  seed("base");
  await setWidth(page, 1280);
  await loginOperator(page);
  await page.goto(`${UI_URL}/approvals`, { waitUntil: "load" });
  const empty = page.locator(".empty-state");
  await expect(empty).toHaveText("No active or decided approvals.", { timeout: 15_000 }); // characterization: copy byte-exact
  await page.goto(`${UI_URL}/approvals?status=pending`, { waitUntil: "load" });
  await expect(page.locator(".empty-state")).toHaveText('No approvals with status "pending".'); // characterization
  expect(await page.getByText(/nothing pending for you/i).count()).toBe(0);
  // calm editorial presentation: muted ink on paper, not an error
  const muted = await probe(page, "var(--on-surface-muted)");
  const st = await page.locator(".empty-state").evaluate((e) => ({ c: getComputedStyle(e).color, bl: getComputedStyle(e).borderLeftWidth }));
  expect(st.c).toBe(muted); // characterization
  expect(st.bl, "empty is not an error rail").toBe("0px"); // characterization
  // static pin of the two copy literals in the page source
  const src = nowSource("frontend/src/app/approvals/page.tsx");
  expect(src).toContain('"No active or decided approvals."');
  expect(src).toContain("`No approvals with status \"${statusParam}\".`");
});

// ── TC-4.10: mismatch highlight on paper ──────────────────────────────────────────────────────

test("[TC-4.10] script 4500.00 vs params 450.00: the mismatch row is err-tinted, the only chromatic accent in the diff region, and Approve stays available", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await page.route(`${UI_URL}/api/approvals/${ids.approval}`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const res = await route.fetch();
    const body = await res.json();
    body.param_checks = [
      { field: "currency", param: "invoice.currency", expected: "USD", observed: "USD", matches: true },
      { field: "amount", param: "invoice.amount", expected: "450.00", observed: "4500.00", matches: false },
    ];
    await route.fulfill({ response: res, body: JSON.stringify(body) });
  });
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  await expect(page.locator("tr.param-check.mismatch")).toHaveCount(1);
  const tint = await probe(page, "var(--state-err-tint)");
  const err = await probe(page, "var(--state-err)");
  const surface = await probe(page, "var(--surface)");
  const rows = await page.evaluate(() => {
    const grab = (sel: string) => Array.from(document.querySelectorAll<HTMLElement>(`${sel} td`)).map((td) => ({ bg: getComputedStyle(td).backgroundColor, fg: getComputedStyle(td).color }));
    return { bad: grab("tr.param-check.mismatch"), ok: grab("tr.param-check:not(.mismatch)") };
  });
  for (const td of rows.bad) expect(td.bg, "SECURITY(6): mismatch cells paint the error tint").toBe(tint); // characterization
  for (const td of rows.ok) {
    expect(td.bg, "matching row is not tinted").not.toBe(tint);
    expect(chromaOf(td.fg), "matching row text is near-colorless ink").toBeLessThan(0.03);
  }
  expect(rows.bad[2]!.fg, "the Expected cell speaks in the error hue").toBe(err); // characterization
  // the diff region carries no other chromatic accent than the err family
  const chromatic = await page.evaluate(() => {
    const out = new Set<string>();
    for (const el of Array.from(document.querySelectorAll<HTMLElement>("tr.param-check:not(.mismatch) td, .fields-table td"))) {
      const cs = getComputedStyle(el);
      out.add(cs.color);
      out.add(cs.backgroundColor);
    }
    return [...out];
  });
  for (const c of chromatic) {
    if (c === "rgba(0, 0, 0, 0)") continue;
    expect(chromaOf(c), `non-mismatch cell color ${c} is not chromatic`).toBeLessThan(0.03);
  }
  void surface;
  await expect(page.getByRole("button", { name: /^Approve/ })).toBeEnabled(); // never auto-rejects
});

// ── SECURITY (5): disabled vs enabled ─────────────────────────────────────────────────────────

test("[TC-4.3] SECURITY a disabled decision button is visibly distinct from an enabled one", async ({ page }) => {
  const ids = seed("pending_approval") as unknown as Ids;
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const read = () =>
    page.evaluate(() => {
      const b = Array.from(document.querySelectorAll<HTMLButtonElement>("section.card > p.row > button")).find((x) => /^Reject/.test(x.textContent ?? ""))!;
      const s = getComputedStyle(b);
      return { opacity: s.opacity, cursor: s.cursor, color: s.color, bc: s.borderTopColor, bg: s.backgroundColor, disabled: b.disabled };
    });
  const enabled = await read();
  expect(enabled.disabled).toBe(false);
  await page.getByRole("button", { name: /^Approve/ }).click();
  await expect(page.locator("section.card .badge")).toHaveText("Approved");
  const disabled = await read();
  expect(disabled.disabled).toBe(true);
  const distinct = disabled.opacity !== enabled.opacity || disabled.cursor !== enabled.cursor;
  expect(distinct, `disabled differs by opacity or cursor (enabled ${enabled.opacity}/${enabled.cursor}, disabled ${disabled.opacity}/${disabled.cursor})`).toBe(true); // characterization
  expect(disabled.color, "disabled ink is muted").not.toBe(enabled.color); // characterization
});

// ── SECURITY (7)/TC-4.2: secret chip and withheld text ────────────────────────────────────────

test("[TC-4.2] SECURITY a secret-ref field renders as a chip, the literal never reaches the DOM, and hidden fields still read 'value withheld'", async ({ page }) => {
  const ids = seed("approval_secret_ref") as unknown as Ids;
  await page.route(`${UI_URL}/api/approvals/${ids.approval}`, async (route) => {
    if (route.request().method() !== "GET") return route.fallback();
    const res = await route.fetch();
    const body = await res.json();
    body.payload.fields.push({ name: "csrf_token", label: "Security token", type: "hidden", hidden: true, value: null, present: true });
    await route.fulfill({ response: res, body: JSON.stringify(body) });
  });
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const chip = page.locator('[data-testid="secret-chip"]');
  await expect(chip).toHaveCount(1); // characterization
  await expect(chip).toContainText("mock_password");
  const html = await page.content();
  expect(html, "no raw [secret:...] literal in the DOM").not.toMatch(/\[secret:/); // characterization
  expect(html).not.toMatch(/hunter2|s3cret/i);
  await expect(page.getByText(/value withheld/)).toHaveCount(1); // characterization
  // the chip keeps its dashed-outline treatment on paper (distinct from a plain value)
  expect(await chip.evaluate((e) => getComputedStyle(e).borderTopStyle)).toBe("dashed"); // characterization
});

// ── TC-4.11: long value expander, motion on and reduced ───────────────────────────────────────

test("[TC-4.11] 2000-char value: truncation + expander keep the full value reachable; reveal transitions with --duration-base only, instantly under reduced motion", async ({ page }) => {
  const ids = seed("approval_long_value") as unknown as Ids & { value_len: number };
  await setWidth(page, 1280);
  await loginOperator(page);
  await gotoApproval(page, ids.approval);
  const desc = page.getByLabel("Description");
  await expect(desc).toContainText("…"); // characterization
  const toggle = desc.getByRole("button", { name: /Show full value/ });
  const base = await page.evaluate(() => {
    const s = document.createElement("span");
    s.style.transitionDuration = "var(--duration-base)";
    document.body.appendChild(s);
    const v = getComputedStyle(s).transitionDuration;
    s.remove();
    return v;
  });
  const dur = await toggle.evaluate((e) => getComputedStyle(e).transitionDuration);
  // S3 NEW: the expander control's transitions are exactly --duration-base (200ms), nothing faster/slower
  expect(new Set(dur.split(",").map((x) => x.trim())), `expander transition-duration ${dur} must be only ${base}`).toEqual(new Set([base]));
  await toggle.click();
  await expect(desc).not.toContainText("…"); // characterization
  expect(((await desc.innerText()).length), "full 2000-char value reachable").toBeGreaterThanOrEqual(ids.value_len);
  await expect(page.locator('[data-testid="hash-strip"]')).toHaveText(ids.hash);

  await page.emulateMedia({ reducedMotion: "reduce" });
  const reduced = await desc.getByRole("button", { name: /Hide/ }).evaluate((e) => getComputedStyle(e).transitionDuration);
  for (const part of reduced.split(",")) {
    expect(parseFloat(part), `under reduced motion the reveal is instant (${reduced})`).toBeLessThanOrEqual(0.001);
  }
});
