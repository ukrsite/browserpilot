import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginAuditor, seed, UI_URL, REPO } from "./helpers/login";

// Slice 7 — Nav shell + layout order (ui-modernization TC-1.4, FR-77, AC-36; UC-1 nav invariant).
// The DOM-order invariant (<main> precedes <nav> in the shell, nav lifted visually on top by flex
// `order`) already holds at base 58e14d6 by the mvp TC-23.1 design — this spec CHARACTERIZES it
// against the modernized surface and asserts the referenced mvp evidence files stay byte-identical
// (plan §0.5-2). Class-level assertions only; the skip-link name is asserted exactly as TC-23.1 (mvp)
// sees it. The persistent root-level Next.js route-announcer div is never counted (it is a role=alert
// node on every page; no raw getByRole("alert") assertions live here).

type Route = { path: string; name: string };

function routes(ids: Record<string, string>): Route[] {
  return [
    { path: "/tasks", name: "/tasks" },
    { path: "/tasks/new", name: "/tasks/new" },
    { path: `/tasks/${ids.SUCCEEDED}`, name: "/tasks/:id" },
    { path: `/tasks/${ids.SUCCEEDED}/verification`, name: "/tasks/:id/verification" },
    { path: "/approvals", name: "/approvals" },
    { path: `/approvals/${ids.approval}`, name: "/approvals/:id" },
    { path: "/audit", name: "/audit" },
  ];
}

/** Structural + visual shell order of the current page, read from the live DOM. */
async function shellOrder(page: import("@playwright/test").Page): Promise<{
  mainFollowsNav: boolean;
  navBeforeMainVisually: boolean;
  navOrder: string;
  shellDisplay: string;
  shellDirection: string;
}> {
  return page.evaluate(() => {
    const main = document.querySelector("main");
    const nav = document.querySelector("header.nav");
    const shell = document.querySelector(".shell");
    if (!main || !nav || !shell) throw new Error("shell nodes missing: main/header.nav/.shell");
    const following = Node.DOCUMENT_POSITION_FOLLOWING;
    const navAboveMain = (nav.getBoundingClientRect().bottom as number) <= main.getBoundingClientRect().top + 1;
    return {
      mainFollowsNav: (main.compareDocumentPosition(nav) & following) === following,
      navBeforeMainVisually: navAboveMain,
      navOrder: getComputedStyle(nav).order,
      shellDisplay: getComputedStyle(shell).display,
      shellDirection: getComputedStyle(shell).flexDirection,
    };
  });
}

test("[TC-1.4] every content route keeps <main> before <nav> in the DOM, nav flex-lifted visually on top", async ({ page }) => {
  const ids = seed("all_states") as unknown as { SUCCEEDED: string; approval: string };
  await loginAuditor(page);
  for (const route of routes(ids)) {
    await page.goto(`${UI_URL}${route.path}`, { waitUntil: "domcontentloaded" });
    const order = await shellOrder(page);
    // DOM invariant: <nav> follows <main> in document order (tab reaches content first — FR-77).
    expect(order.mainFollowsNav, `${route.name}: <main> must precede <nav> in DOM order`).toBe(true);
    // Mechanism: the shell is a flex column and the nav carries the negative flex order.
    expect(order.shellDisplay, `${route.name}: shell must lay out as flex`).toBe("flex");
    expect(order.shellDirection, `${route.name}: shell must be a column`).toBe("column");
    expect(order.navOrder, `${route.name}: nav must be lifted by flex order -1`).toBe("-1");
    // Visual consequence: the nav band sits above the content.
    expect(order.navBeforeMainVisually, `${route.name}: nav must render above <main>`).toBe(true);
  }
});

test("[TC-1.4] tab order is skip link → content → nav last; identical structure/behavior to TC-23.1 (mvp)", async ({ page }) => {
  seed("all_states");
  await loginAuditor(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  // rows arrive asynchronously — tabbing before they exist would strand focus (TC-23.1's own guard)
  await expect(page.locator("table tbody td a").first()).toBeVisible();

  const zone = () =>
    page.evaluate(() => {
      const a = document.activeElement;
      const main = document.querySelector("main");
      const nav = document.querySelector("header.nav");
      return {
        inMain: !!a && !!main && main.contains(a),
        inNav: !!a && !!nav && nav.contains(a),
        text: a?.textContent?.trim() ?? "",
      };
    });

  // First Tab: the skip link (unchanged name, first focusable stop inside <main>).
  await page.keyboard.press("Tab");
  await expect(page.getByRole("link", { name: /skip to task list/i })).toBeVisible();
  const first = await zone();
  expect(first.inMain, "first Tab must land inside <main>").toBe(true);
  expect(first.inNav, "first Tab must NOT land in the nav").toBe(false);
  expect(first.text).toMatch(/skip to task list/i);

  // Second stop: content, not nav — TC-23.1's row link.
  await page.keyboard.press("Tab");
  const second = await zone();
  expect(second.inMain, "second Tab must still be inside <main> (content first)").toBe(true);
  expect(second.inNav).toBe(false);
  expect(second.text.length, "content stop must carry text").toBeGreaterThan(0);

  // Keep tabbing to the end of the page sequence: every pre-nav stop is in <main>, and the
  // first stop inside the nav shell is its first link — the nav is last (FR-77 / AC-36).
  let sawContent = true; // the second stop was already content inside <main>
  let navReached = false;
  for (let i = 0; i < 60 && !navReached; i += 1) {
    await page.keyboard.press("Tab");
    const z = await zone();
    if (z.inNav) {
      navReached = true;
      expect(z.text, "first nav stop must be its first link").toBe("Tasks");
    } else {
      expect(z.inMain, "no stop may sit outside <main> before the nav").toBe(true);
      sawContent = true;
    }
  }
  expect(navReached, "tab sequence must end in the nav shell within 60 stops").toBe(true);
  expect(sawContent, "content must be reachable before the nav").toBe(true);

  // Shell polish: the focused nav link shows the token focus ring (2px solid --accent), no new
  // colors — the outline color must equal the accent token's computed value.
  const ring = await page.evaluate(() => {
    const a = document.activeElement;
    if (!a) throw new Error("no focused element");
    const s = getComputedStyle(a);
    // the token resolved to its browser serialization (oklch after mistral S1), same form as outlineColor
    const probe = document.createElement("span");
    probe.style.color = "var(--accent)";
    document.body.appendChild(probe);
    const accent = getComputedStyle(probe).color;
    probe.remove();
    return { width: s.outlineWidth, style: s.outlineStyle, color: s.outlineColor, accent };
  });
  expect(ring.width).toBe("2px");
  expect(ring.style).toBe("solid");
  expect(ring.color, "focus ring must paint the --accent token").toBe(ring.accent);

  // The TC-23.1 (mvp) outcome itself: from the top of the page, skip link → row link → Enter opens
  // the detail (reset focus with a fresh load; the walk above ended on the nav).
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("table tbody td a").first()).toBeVisible();
  await page.keyboard.press("Tab"); // skip link
  await page.keyboard.press("Tab"); // first row link
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/tasks\/[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-/);
});

test("[TC-1.4] evidence legs a11y.spec.ts and session.spec.ts stay byte-identical to base 58e14d6", async () => {
  // Suite-reference zero-diff half (plan §0.5-2): the TC-23.1 (mvp) assertions S7 re-asserts above
  // live in these pre-existing files; the slice's Verify re-runs them UNMODIFIED as product-regression
  // evidence in a separate, unconsumed test:ui invocation.
  for (const file of ["frontend/tests/e2e/a11y.spec.ts", "frontend/tests/e2e/session.spec.ts"]) {
    let status = 0;
    try {
      execFileSync("git", ["diff", "58e14d6", "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
    } catch (err) {
      status = (err as { status?: number }).status ?? -1;
    }
    expect(status, `${file} must be byte-identical to base 58e14d6 (NFR-24 / AC-32)`).toBe(0);
  }
});
