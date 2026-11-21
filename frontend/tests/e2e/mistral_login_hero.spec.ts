// mistral-redesign Slice 4 — editorial login hero + nav shell (QA TC-1.1 .. TC-1.9, TC-2.8, TC-2.11;
// UC-1 incl. EC1, UC-2-A1/E1).
//
// Serialization doctrine (as mistral_tasks.spec.ts / mistral_approvals.spec.ts): color expectations are
// resolved IN THE BROWSER via a throwaway probe span and compared as raw computed strings.
//
// Red discipline: assertions are either S4 new-identity facts (RED against the pre-S4 markup/CSS) or
// carry a `// characterization:` comment (a carry-forward already true at the slice-3 base — the
// credential-form mechanics that the hero rewrite must not move).
//
// S4 new-identity contract (RED pre-S4): a `.hero` headline (32px / 700 / -0.02em) on /login; the
// credential form sits in a white raised flat hairline panel; pill nav active state.
import { test, expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { login, loginOperator, loginAuditor, runSeed, seed, REPO, UI_URL, OLIVIA_PASSWORD, RITA_PASSWORD } from "./helpers/login";

const BASE = "726ed3f"; // mistral feature base (the mvp suite-ref specs are byte-identical to it)
const LOGIN_REL = "frontend/src/app/login/page.tsx";
const ANNOUNCER = "#__next-route-announcer__";
const ALERT = `[role="alert"]:not(${ANNOUNCER})`; // Next's route announcer is a role=alert node on every route

test.beforeEach(() => {
  runSeed(["cancel-live"]); // ensure users exist (fresh-stack-login-needs-seeded-users)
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

function baseSource(rel: string): string {
  return execFileSync("git", ["show", `${BASE}:${rel}`], { cwd: REPO, encoding: "utf8" });
}
function nowSource(rel: string): string {
  return fs.readFileSync(path.join(REPO, rel), "utf8");
}

/** The credential <form ...>...</form> block only: the hero may add markup AROUND it, never inside. */
function formBlock(src: string): string {
  const m = src.match(/<form\b[\s\S]*?<\/form>/);
  if (!m) throw new Error("no <form> block found in login page source");
  return m[0];
}

function stripClassNames(src: string): string {
  return src
    .replace(/\s*className=(?:"[^"]*"|\{`[^`]*`\}|\{[^{}]*\})/g, "")
    .replace(/\s+/g, " ")
    .trim();
}

function markupContract(src: string): string[] {
  const attrs = [...src.matchAll(/\b(id|role|name|htmlFor|data-testid|aria-[a-z]+|type|href|tabIndex|method|autoComplete)=("[^"]*"|\{[^}]*\})/g)].map((m) => `${m[1]}=${m[2]}`);
  const texts = [...src.matchAll(/>\s*([^<>{}\n][^<>{}]*?)\s*</g)].map((m) => m[1]!.replace(/\s+/g, " ").trim()).filter((t) => t.length > 0);
  return [...attrs, ...texts];
}

async function setWidth(page: Page, w: number): Promise<void> {
  await page.setViewportSize({ width: w, height: 800 });
}

async function gotoLogin(page: Page): Promise<void> {
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await expect(page.getByLabel("Username")).toBeVisible();
}

const HERO_H = ".hero h1, h1.hero";

// ── TC-1.1 hero computed identity at 1280 and 375 ─────────────────────────────────────────────

for (const width of [1280, 375]) {
  test(`[TC-1.1] hero identity at ${width}px: 32px/700/-0.02em headline, paper ground, flat white hairline card, 999px ink pill`, async ({ page }) => {
    await setWidth(page, width);
    await gotoLogin(page);
    const head = page.locator(HERO_H).first();
    await expect(head, "a .hero headline exists on /login").toBeVisible();
    const h = await head.evaluate((e) => {
      const s = getComputedStyle(e);
      return { fs: parseFloat(s.fontSize), fw: s.fontWeight, ls: parseFloat(s.letterSpacing), tt: s.textTransform };
    });
    expect(h.fs).toBe(32);
    expect(h.fw).toBe("700");
    expect(Math.abs(h.ls - -0.64), `letter-spacing ${h.ls}px ~ -0.02em`).toBeLessThan(0.1);
    expect(h.tt).not.toBe("uppercase");

    // paper ground
    const bodyBg = await page.evaluate(() => getComputedStyle(document.body).backgroundColor);
    expect(bodyBg).toBe(await probe(page, "var(--bg)"));

    // form card: white raised, 1px hairline, flat
    const card = await page.locator("form").evaluate((f) => {
      let el: HTMLElement | null = f as HTMLElement;
      // the panel is the form itself or its nearest ancestor carrying a border
      while (el && parseFloat(getComputedStyle(el).borderTopWidth) === 0 && el.tagName !== "MAIN") el = el.parentElement;
      const s = getComputedStyle(el!);
      return { bw: s.borderTopWidth, bc: s.borderTopColor, bg: s.backgroundColor, shadow: s.boxShadow };
    });
    expect(card.bw).toBe("1px");
    expect(card.bc).toBe(await probe(page, "var(--border)"));
    expect(card.bg).toBe(await probe(page, "var(--surface-raised)"));
    expect(card.shadow).toBe("none");

    // CTA: 999px ink-filled pill
    const cta = await page.getByRole("button", { name: /^Log in/ }).evaluate((b) => {
      const s = getComputedStyle(b);
      return { r: s.borderTopLeftRadius, bg: s.backgroundColor, bw: s.borderTopWidth, h: b.getBoundingClientRect().height };
    });
    expect(cta.r).toBe("999px");
    expect(cta.bg).toBe(await probe(page, "var(--on-surface)"));
    expect(cta.bw).toBe("1px");
    expect(cta.h).toBeGreaterThanOrEqual(40);

    // no uppercase letter-spaced labels anywhere on the page
    const upper = await page.evaluate(() =>
      [...document.querySelectorAll("main *")].filter((e) => getComputedStyle(e).textTransform === "uppercase").length,
    );
    expect(upper, "zero uppercase labels").toBe(0);
    expect(await page.locator("[style]:not(#__next-route-announcer__):not(next-route-announcer)").count(), "zero inline style").toBe(0);
  });
}

// ── TC-1.2 shell order + first-Tab sequence; TC-23.1 (mvp) unmodified ─────────────────────────

test("[TC-1.2] /login keeps <main> before <nav> and the content-before-nav tab sequence; TC-23.1 carrier specs zero-diff", async ({ page }) => {
  // characterization: the hero must not reorder the shell (FR-77 / TC-23.1 mvp)
  await gotoLogin(page);
  const order = await page.evaluate(() => {
    const main = document.querySelector("main")!;
    const nav = document.querySelector("header.nav")!;
    return (main.compareDocumentPosition(nav) & Node.DOCUMENT_POSITION_FOLLOWING) === Node.DOCUMENT_POSITION_FOLLOWING;
  });
  expect(order, "<main> precedes <nav> in DOM order").toBe(true);
  // /login has no skip link (it is a list-page affordance): content first, nav-lift last
  const seq: string[] = [];
  for (let i = 0; i < 4; i++) {
    await page.keyboard.press("Tab");
    seq.push(await page.evaluate(() => { const e = document.activeElement as HTMLElement; return e.id || e.tagName; }));
  }
  expect(seq.slice(0, 3), "tab order: username, password, submit").toEqual(["username", "password", "BUTTON"]);
  // zero-diff vs base for the mvp suite-ref specs; modernization_nav.spec.ts is intentionally excluded (S1 re-anchored it)
  for (const f of [
    "frontend/tests/e2e/session.spec.ts",
    "frontend/tests/e2e/a11y.spec.ts",
    "frontend/tests/e2e/load_failures.spec.ts",
    "frontend/tests/ui/acceptance_happy_path.spec.ts",
  ]) {
    expectZeroDiff(f);
  }
});

// ── TC-1.3 login contract (network capture) ───────────────────────────────────────────────────

test("[TC-1.3] Olivia logs in through the hero: one POST /api/auth/login (200, session cookie), lands on /tasks", async ({ page }) => {
  // characterization: session/CSRF/cookie contract unchanged
  const posts: { url: string; status: number }[] = [];
  page.on("response", (r) => {
    if (r.request().method() === "POST" && r.url().includes("/auth/login")) posts.push({ url: r.url(), status: r.status() });
  });
  await loginOperator(page);
  expect(posts).toHaveLength(1);
  expect(posts[0]!.status).toBe(200);
  expect((await page.context().cookies()).length).toBeGreaterThan(0);
  for (const f of ["frontend/src/lib/api.ts", "frontend/src/lib/csrf.ts", "frontend/src/lib/session.ts"]) expectZeroDiff(f);
});

// ── TC-1.4 Rita through the same hero ─────────────────────────────────────────────────────────

test("[TC-1.4] Rita logs in via the hero form: read-only nav, no password in the DOM", async ({ page }) => {
  seed("base");
  await login(page, "rita", RITA_PASSWORD);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByRole("link", { name: "New task" })).toHaveCount(0); // characterization: auditor read-only
  expect(await page.content()).not.toContain(RITA_PASSWORD);
});

// ── TC-1.5 keyboard-only login, focus ring at every stop ──────────────────────────────────────

test("[TC-1.5] keyboard-only login: every stop has a visible >=2px focus ring and Enter submits", async ({ page }) => {
  await gotoLogin(page);
  await expect(page.locator(HERO_H).first(), "hero present while tabbing").toBeVisible();
  const stops: string[] = [];
  for (let i = 0; i < 8; i++) {
    await page.keyboard.press("Tab");
    const info = await page.evaluate(() => {
      const e = document.activeElement as HTMLElement;
      const s = getComputedStyle(e);
      return { tag: e.tagName, id: e.id, os: s.outlineStyle, ow: parseFloat(s.outlineWidth), oc: s.outlineColor };
    });
    if (info.tag === "BODY") break;
    expect(info.os, `${info.tag}#${info.id} focus ring style`).not.toBe("none");
    expect(info.ow).toBeGreaterThanOrEqual(2);
    stops.push(info.id || info.tag);
    if (info.id === "password") {
      await page.keyboard.type(OLIVIA_PASSWORD);
      await page.keyboard.press("Shift+Tab");
      await page.keyboard.type("olivia");
      await page.keyboard.press("Tab");
      await page.keyboard.press("Enter");
      break;
    }
    if (info.id === "username") continue;
  }
  await page.waitForURL(/\/tasks$/, { timeout: 15_000 });
  expect(stops).toContain("username");
  expect(stops).toContain("password");
});

// ── TC-1.6 / TC-1.7 error treatment ───────────────────────────────────────────────────────────

async function readErrorPanel(page: Page) {
  const panel = page.locator(ALERT).first();
  await expect(panel).toBeVisible();
  return panel.evaluate((e) => {
    const s = getComputedStyle(e);
    return { text: e.textContent?.trim(), rail: s.borderLeftWidth, railColor: s.borderLeftColor, shadow: s.boxShadow };
  });
}

test("[TC-1.6] wrong password and unknown user give the identical generic 401 panel with a 3px coral rail", async ({ page }) => {
  await gotoLogin(page);
  const out = [];
  for (const user of ["olivia", "no-such-user-zz"]) {
    await page.getByLabel("Username").fill(user);
    await page.getByLabel("Password").fill("definitely-wrong");
    await page.getByRole("button", { name: /^Log in/ }).click();
    await expect(page.locator(ALERT).first()).toContainText(/invalid username or password/i);
    out.push(await readErrorPanel(page));
    await page.getByRole("button", { name: /^Log in/ }).isEnabled();
  }
  expect(out[0]).toEqual(out[1]); // characterization: no enumeration difference
  const coral = await probe(page, "var(--state-err)");
  expect(out[0]!.rail).toBe("3px");
  expect(out[0]!.railColor).toBe(coral);
  expect(out[0]!.shadow).toBe("none");
});

test("[TC-1.7] a throttled 429 renders its envelope message in the same coral-rail treatment", async ({ page }) => {
  await page.route("**/auth/login", (route) =>
    route.fulfill({
      status: 429,
      headers: { "content-type": "application/json", "retry-after": "30" },
      body: JSON.stringify({ error: { code: "LOGIN_THROTTLED", message: "Too many failed attempts. Try again later." } }),
    }),
  );
  await gotoLogin(page);
  await page.getByLabel("Username").fill("olivia");
  await page.getByLabel("Password").fill("whatever");
  await page.getByRole("button", { name: /^Log in/ }).click();
  await expect(page.locator(ALERT).first()).toContainText("Too many failed attempts. Try again later.");
  const p = await readErrorPanel(page);
  expect(p.rail).toBe("3px");
  expect(p.railColor).toBe(await probe(page, "var(--state-err)"));
  expect(p.shadow).toBe("none");
});

// ── TC-1.8 credential form mechanics: POST, byte-identical form DOM, JS-disabled submit ───────

test("[TC-1.8] credential form declares method=post and its DOM/field names/tab order are byte-identical to the base", async ({ page }) => {
  // characterization: commit 1c20b14 guard + form DOM frozen (class-level changes only)
  const now = nowSource(LOGIN_REL);
  const base = baseSource(LOGIN_REL);
  expect(formBlock(now)).toContain('method="post"');
  expect(stripClassNames(formBlock(now)), "form block: only className values may change vs base").toBe(stripClassNames(formBlock(base)));
  expect(markupContract(formBlock(now))).toEqual(markupContract(formBlock(base)));
  for (const lit of ['name="username"', 'name="password"', 'type="password"', 'autoComplete="username"', 'autoComplete="current-password"', 'id="username"', 'id="password"', "Log in"]) {
    expect(formBlock(now), `pinned literal ${lit}`).toContain(lit);
  }
  // live DOM: method attribute and field order
  await gotoLogin(page);
  expect(await page.locator("form").getAttribute("method")).toBe("post");
  expect(await page.locator("form input").evaluateAll((els) => els.map((e) => (e as HTMLInputElement).name))).toEqual(["username", "password"]);
});

test("[TC-1.8] JS-disabled submit still POSTs with zero credentials in any URL", async ({ browser }) => {
  // characterization: un-hydrated native submit must never GET-serialize credentials
  const ctx = await browser.newContext({ javaScriptEnabled: false });
  const page = await ctx.newPage();
  const reqs: { method: string; url: string }[] = [];
  page.on("request", (r) => reqs.push({ method: r.method(), url: r.url() }));
  try {
    await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
    await page.getByLabel("Username").fill("olivia");
    await page.getByLabel("Password").fill(OLIVIA_PASSWORD);
    await page.getByRole("button", { name: /^Log in/ }).click();
    await page.waitForLoadState("load");
    const nav = reqs.filter((r) => r.url.includes("/login") && r.method !== "GET" || /[?&](username|password)=/.test(r.url));
    expect(nav.some((r) => r.method === "POST"), "the native submit is a POST").toBe(true);
    for (const r of reqs) {
      expect(r.url, `no credentials in ${r.method} ${r.url}`).not.toMatch(/[?&](username|password)=/);
      expect(r.url).not.toContain(OLIVIA_PASSWORD);
    }
  } finally {
    await ctx.close();
  }
});

// ── TC-1.9 password-field exposure ────────────────────────────────────────────────────────────

test("[TC-1.9] password field: no visibility toggle or extra affordance, value never leaves the input", async ({ page }) => {
  await gotoLogin(page);
  const pw = page.locator("#password");
  await pw.fill("canary-Pw-91273");
  // characterization: affordance set equals base — one password input, one submit button, no toggle
  expect(await pw.getAttribute("type")).toBe("password");
  expect(await page.locator("form button").count()).toBe(1);
  expect(await page.locator("form input").count()).toBe(2);
  expect(await page.locator('input[type="text"][name="password"], [aria-pressed], [data-testid*="reveal"]').count()).toBe(0);
  const outside = await page.evaluate(() => {
    const own = document.getElementById("password")!;
    own.setAttribute("data-probe", "1");
    const html = document.documentElement.outerHTML;
    return { attrLeak: own.getAttribute("value"), count: html.split("canary-Pw-91273").length - 1 };
  });
  expect(outside.attrLeak).toBeNull();
  expect(outside.count, "typed value is not serialized into any DOM attribute or text").toBe(0);
  expect(await pw.getAttribute("autocomplete")).toBe("current-password");
  // new-identity: hero present while the form is unchanged
  await expect(page.locator(HERO_H).first()).toBeVisible();
});

// ── TC-2.8 Rita nav shell at the new identity ─────────────────────────────────────────────────

test("[TC-2.8] nav shell: active link is a pill with aria-current + underline via classes, sentence-case labels, read-only for Rita", async ({ page }) => {
  seed("base");
  await loginAuditor(page);
  for (const route of ["/tasks", "/approvals", "/audit"]) {
    await page.goto(`${UI_URL}${route}`, { waitUntil: "load" });
    const active = page.locator('header.nav nav a[aria-current="page"]');
    await expect(active, `${route}: exactly one active link`).toHaveCount(1);
    const a = await active.evaluate((e) => {
      const s = getComputedStyle(e);
      return { r: s.borderTopLeftRadius, ul: s.textDecorationLine, inline: e.hasAttribute("style") };
    });
    expect(a.r, `${route}: pill active state`).toBe("999px");
    expect(a.ul).toContain("underline");
    expect(a.inline, "no inline style").toBe(false);
    const labels = await page.locator("header.nav nav a").allInnerTexts();
    for (const l of labels) {
      expect(l, "sentence case: capital then lowercase, never ALL CAPS").toMatch(/^[A-Z][a-z]/);
    }
    const tt = await page.locator("header.nav nav a").evaluateAll((els) => els.map((e) => getComputedStyle(e).textTransform));
    expect(tt.every((t) => t === "none")).toBe(true);
    expect(await page.locator("[style]:not(#__next-route-announcer__):not(next-route-announcer)").count()).toBe(0);
  }
  // characterization: Nav keeps aria-current literals and DOM order contract; auditor sees no New task link
  expect(markupContract(nowSource("frontend/src/components/Nav.tsx"))).toEqual(markupContract(baseSource("frontend/src/components/Nav.tsx")));
  await expect(page.getByRole("link", { name: "New task" })).toHaveCount(0);
  for (const f of ["frontend/tests/e2e/session.spec.ts", "frontend/tests/e2e/a11y.spec.ts"]) expectZeroDiff(f); // TC-23.1 carriers unmodified
});

// ── TC-2.11 unauthenticated visits land on the hero ───────────────────────────────────────────

test("[TC-2.11] unauthenticated visits to every content route redirect to /login, which renders the hero", async ({ page }) => {
  const id = "00000000-0000-4000-8000-000000000000";
  for (const route of ["/tasks", "/tasks/new", `/tasks/${id}`, `/tasks/${id}/verification`, "/approvals", `/approvals/${id}`, "/audit"]) {
    await page.goto(`${UI_URL}${route}`, { waitUntil: "load" });
    await expect(page, `${route} bounces`).toHaveURL(/\/login/);
    await expect(page.locator(HERO_H).first(), `${route}: hero renders at the new identity`).toBeVisible();
  }
  // characterization: TC-19.7 / TC-1.1 (mvp) carriers unmodified
  expectZeroDiff("frontend/tests/e2e/session.spec.ts");
});
