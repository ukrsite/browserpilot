import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginAuditor, loginOperator, seed, UI_URL, REPO } from "./helpers/login";

// Slice 8a (amendment) — console shell polish (ui-modernization TC-1.12; user design review
// 2026-11-11). Two presentation defects the S1–S7 restyle left on the branch: (1) header.nav's
// inner <nav> is a plain block, so its links render flush against each other — the 14px flex gap
// lives on the HEADER and never reaches these children; (2) the /tasks <caption> falls back to the
// UA default center, floating the uppercase title mid-page over a left-aligned table.
// The fix is two additive globals.css rules; the DOM is frozen (scope decision 2026-11-11) —
// Nav.tsx and tasks/page.tsx must carry no change, asserted by the third leg.
// Class-level assertions only; no raw hex, no style attributes (design.md token authority/CSP).

test("[TC-1.12] console nav links lay out as a spaced flex row — no flush-joined link pair", async ({ page }) => {
  seed("all_states"); // fresh stacks seed no users — olivia must exist before loginOperator
  await loginOperator(page); // operator sees all five links (incl. New task)
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator("header.nav nav a"), "operator nav exposes 5 links").toHaveCount(5);

  const geom = await page.evaluate(() => {
    const nav = document.querySelector("header.nav nav");
    if (!nav) throw new Error("header.nav nav missing");
    const s = getComputedStyle(nav);
    const rects = Array.from(nav.querySelectorAll("a"), (a) => {
      const r = a.getBoundingClientRect();
      return { left: r.left, right: r.right };
    });
    return { display: s.display, columnGap: s.columnGap, rects };
  });
  expect(geom.display, "inner nav must lay out as flex").toBe("flex");
  expect(geom.columnGap, "inner nav column gap must equal the header rhythm (14px)").toBe("14px");
  for (let i = 1; i < geom.rects.length; i += 1) {
    expect(
      geom.rects[i].left - geom.rects[i - 1].right,
      `nav links ${i - 1}→${i} must not touch (bounding boxes need a positive gap)`,
    ).toBeGreaterThan(0.5);
  }
});

test("[TC-1.12] /tasks caption is left-aligned with the table at console and narrow viewports", async ({ page }) => {
  seed("all_states");
  await loginAuditor(page);
  for (const vp of [
    { width: 1280, height: 800 },
    { width: 375, height: 812 },
  ]) {
    await page.setViewportSize(vp);
    await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
    // the table mounts only after the first fetch resolves (S1's skeleton precedes it) — wait it in
    await expect(page.locator("table#task-list caption")).toBeVisible({ timeout: 20_000 });
    const meas = await page.evaluate(() => {
      const cap = document.querySelector("table#task-list caption");
      const th = document.querySelector("table#task-list th");
      if (!cap || !th) throw new Error("caption or header cell missing on /tasks");
      const range = document.createRange();
      range.selectNodeContents(cap);
      return {
        align: getComputedStyle(cap).textAlign,
        runLeft: range.getBoundingClientRect().left,
        thLeft: th.getBoundingClientRect().left,
      };
    });
    expect(meas.align, `caption must compute text-align: left at ${vp.width}px`).toBe("left");
    expect(
      Math.abs(meas.runLeft - meas.thLeft),
      `caption text run must start at the table's left edge at ${vp.width}px (centered fallback drifts)`,
    ).toBeLessThanOrEqual(2);
  }
});

test("[TC-1.12] the DOM stays frozen — the zero-edit components carry no working-tree change", async () => {
  // Amendment scope (2026-11-11): console polish is CSS-only. This leg passes at red too — it is a
  // guard leg proving the fix never needs a DOM edit, not a new behavior (declared characterization).
  // mistral-redesign S1 structural edit (plan D-5): the pin list retargets from Nav.tsx +
  // tasks/page.tsx (which mistral S2 legitimately edits) to StatusBadge.tsx + ValueCell.tsx — the
  // components mistral keeps at zero edit, so the frozen-DOM guard keeps guarding something.
  for (const file of ["frontend/src/components/StatusBadge.tsx", "frontend/src/components/ValueCell.tsx"]) {
    let status = 0;
    try {
      execFileSync("git", ["diff", "--exit-code", "--", file], { cwd: REPO, stdio: "pipe" });
    } catch (err) {
      status = (err as { status?: number }).status ?? -1;
    }
    expect(status, `${file} must be untouched — polish is CSS-only and mistral-redesign keeps this component at zero edit`).toBe(0);
  }
});
