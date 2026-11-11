import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, seed, UI_URL, REPO } from "./helpers/login";

// Slice 1 tracer — ui-modernization /tasks vertical cut (skeleton + sticky header + shared
// tri-state utilities). Cases: docs/qa/ui-modernization_test_cases.md §3.2 (TC-2.1, TC-2.2,
// TC-2.3, TC-2.7); plan §0.5 tag discipline (discrete [TC-x.y] titles; TC-2.2 is a
// suite-reference case: re-assertion + zero-diff on the referenced pre-existing spec).
// Class-level DOM assertions only — no id/role/name/text changes are asserted beyond the
// literals "No tasks yet." and the badge/rail facts the base commit already produced.

/** Delay the first GET matching urlGlob (route intercept, per load_failures.spec.ts's pattern);
 *  later requests fall through untouched. Returns nothing — the first request simply resolves
 *  `ms` late, which is exactly the "first fetch pending" window the skeleton cases observe. */
async function delayFirstGet(page: import("@playwright/test").Page, urlGlob: string, ms: number): Promise<void> {
  let first = true;
  await page.route(urlGlob, async (route) => {
    if (route.request().method() !== "GET") {
      await route.fallback();
      return;
    }
    if (first) {
      first = false;
      await new Promise((resolve) => setTimeout(resolve, ms));
    }
    await route.fallback();
  });
}

test("[TC-2.1] a delayed first fetch shows the aria-busy skeleton, never row text or inline styles", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  // loginOperator lands on /tasks, where the page's poll could consume the delayed "first GET"
  // before our navigation does — park on a blank page (stops the timers), register the delay,
  // then enter /tasks so the very next GET is the one we hold.
  await page.goto("about:blank");
  await delayFirstGet(page, "**/api/tasks", 3000);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });

  // Pending window: the list area renders the loading skeleton — an element with the skeleton
  // class carrying aria-busy (FR-73), NOT blank space and NOT any final row content.
  const skeleton = page.locator(".skeleton");
  await expect(skeleton).toBeVisible();
  await expect(skeleton).toHaveAttribute("aria-busy", "true");
  // Zero task-row text while pending: no seeded instruction snippet, no status badge cells.
  await expect(page.getByText("Queue-me later: create a customer for Delta Rooftops.")).toHaveCount(0);
  await expect(page.getByRole("cell", { name: "Succeeded", exact: true })).toHaveCount(0);
  // Zero elements carrying a [style] attribute inside the table region (token-only skeleton —
  // CSP forbids inline styles; the whole page must stay style-attribute-free).
  await expect(page.locator("main [style]")).toHaveCount(0);

  // Response arrives: content swaps in instantly with NO skeleton residue.
  await expect(page.getByText("Queue-me later: create a customer for Delta Rooftops.")).toBeVisible();
  await expect(skeleton).toHaveCount(0);
  await expect(page.locator('[aria-busy="true"]')).toHaveCount(0);
});

test("[TC-2.2] mvp task-list facts stay row-visible on the modernized surface; task_list.spec.ts stays byte-identical", async ({ page }) => {
  // Suite-reference case (plan §0.5-2): (a) re-assert the same row-visible outcome
  // frontend/tests/e2e/task_list.spec.ts covers on /tasks (TC-19.1 mvp) against the modernized
  // surface; (b) zero-diff on that referenced pre-existing file vs base 58e14d6.
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  for (const badge of ["Pending", "Running", "Succeeded", "Failed", "Cancelled"]) {
    await expect(page.getByRole("cell", { name: badge, exact: true }).first()).toBeVisible();
  }
  await expect(page.getByText("Queue-me later: create a customer for Delta Rooftops.")).toBeVisible();
  await expect(page.locator('[data-testid="queue-pos"]').first()).toHaveText("#1");
  await expect(page.getByRole("cell", { name: /HUMAN_INTERVENTION_REQUIRED/ }).first()).toBeVisible();

  let status = 0;
  try {
    execFileSync("git", ["diff", "58e14d6", "--exit-code", "--", "frontend/tests/e2e/task_list.spec.ts"], {
      cwd: REPO,
      stdio: "pipe",
    });
  } catch (err) {
    status = (err as { status?: number }).status ?? -1;
  }
  expect(status, "task_list.spec.ts must be byte-identical to base 58e14d6 (NFR-24 / AC-32)").toBe(0);
});

test("[TC-2.3] the task table scrolls inside .table-scroll with sticky th, rails unchanged at 3px", async ({ page }) => {
  seed("base");
  await loginOperator(page);
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });

  // FR-72: the table sits in a scroll container and the headers stick inside it.
  await expect(page.locator(".table-scroll")).toHaveCount(1);
  await expect(page.locator(".table-scroll table th").first()).toHaveCSS("position", "sticky");

  // The design.md status-rail signature is unchanged by the restyle: every task row's first
  // cell still computes the 3px left rail the base commit produced (markup untouched: tr.rail-*).
  const rail = page.locator("table.grid tbody tr.rail > td:first-child").first();
  await expect(rail).toHaveCSS("border-left-width", "3px");
});

test("[TC-2.7] a failed load shows the error state, never the empty text; a genuinely empty list shows it", async ({ page }) => {
  // Error leg (FR-75 / UC-2-E1 cross-check): aborted GET renders the error fingerprint and the
  // empty-state literal is NEVER present.
  seed("base");
  await loginOperator(page);
  await page.route("**/api/tasks", (route) =>
    route.request().method() === "GET" ? route.abort() : route.fallback(),
  );
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.locator(".error-state")).toBeVisible();
  await expect(page.getByText("No tasks yet.", { exact: true })).toHaveCount(0);

  // Empty leg (FR-74 / UC-2-EC1): an empty result set renders the literal "No tasks yet." with
  // no error fingerprint — the two selector sets never co-occur.
  await page.unroute("**/api/tasks");
  await page.route("**/api/tasks", async (route) => {
    if (route.request().method() !== "GET") {
      await route.fallback();
      return;
    }
    await route.fulfill({ status: 200, contentType: "application/json", body: '{"items":[],"next_cursor":null}' });
  });
  await page.goto(`${UI_URL}/tasks`, { waitUntil: "domcontentloaded" });
  await expect(page.getByText("No tasks yet.", { exact: true })).toBeVisible();
  await expect(page.locator(".error-state")).toHaveCount(0);
});
