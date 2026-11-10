import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { loginOperator, runSeed, UI_URL } from "../e2e/helpers/login";

// TC-N.3 (plan S9, T3 budget): step commit -> visible in the UI timeline, 100 samples, p95 <= 2.5 s.
// The scripted LOOP run (63 non-sensitive steps) supplies the commits; the task detail page polls on
// its 2 s interval and the sample is the host-side moment the step first reads as terminal in the DOM
// minus the DB's own ``task_steps.finished_at`` (crossed with a one-shot host/DB clock offset probe —
// the DB is the commit clock, the browser is the visibility clock). Sampling stops the instant the
// badge goes terminal, so every step committed before that observation is in the set.

const LOOP_INSTRUCTION = "Create a customer for Beta Heating.";

function psql(sql: string): string {
  const project = process.env.COMPOSE_PROJECT_NAME;
  if (!project) throw new Error("COMPOSE_PROJECT_NAME must be set for the psql sampling helper");
  return execFileSync(
    "docker",
    ["compose", "-p", project, "exec", "-T", "postgres", "psql", "-U", "postgres", "-d", "browserpilot", "-tAc", sql],
    { encoding: "utf8", maxBuffer: 16 * 1024 * 1024 },
  ).trim();
}

const dbNowMs = (): number => Number(psql("SELECT floor(extract(epoch from now())*1000)::bigint"));

test("[TC-N.3] step commit to UI-visible stays p95 <= 2.5 s over 100 samples", async ({ page }) => {
  test.setTimeout(900_000); // two 63-step runs plus the sampling walks
  runSeed(["cancel-live"]); // start from a quiet profile — a leaked gated run would starve every submission here
  runSeed(["script", "loop"]);
  try {
    const h0 = Date.now();
    const db = dbNowMs();
    const h1 = Date.now();
    expect(h1 - h0, "clock probe round trip too slow").toBeLessThan(2000);
    const offset = (h0 + h1) / 2 - db; // host_ms - db_ms at test start

    const samples: number[] = [];
    await loginOperator(page);
    for (let run = 0; run < 4 && samples.length < 100; run++) {
      await page.goto(`${UI_URL}/tasks/new`, { waitUntil: "domcontentloaded" });
      await page.getByLabel("Task request").fill(`${LOOP_INSTRUCTION} (freshness ${run})`);
      await page.getByRole("button", { name: /^Start task/ }).click();
      await page.waitForURL(/\/tasks\/[0-9a-f-]{36}$/, { timeout: 20_000 });
      const taskId = new URL(page.url()).pathname.split("/").pop() as string;

      const seen = new Map<number, number>(); // seq -> host ms first read terminal
      const deadline = Date.now() + 300_000;
      let timedOut = true;
      for (;;) {
        const rows = await page.$$eval('[data-testid="step-list"] > li', (els) =>
          els.map((el) => [
            Number((el.querySelector(".seq")?.textContent ?? "").replace("#", "")),
            (el.querySelector("span.muted")?.textContent ?? "").trim(),
          ] as [number, string]),
        );
        const t = Date.now();
        for (const [seq, state] of rows) {
          if ((state === "succeeded" || state === "failed" || state === "outcome_unknown") && !seen.has(seq)) {
            seen.set(seq, t);
          }
        }
        const terminal =
          (await page.getByText("Succeeded", { exact: true }).first().isVisible()) ||
          (await page.getByText("Failed", { exact: true }).first().isVisible()) ||
          (await page.getByText("Cancelled", { exact: true }).first().isVisible());
        if (terminal) {
          timedOut = false;
          break;
        }
        if (Date.now() > deadline) break;
        await page.waitForTimeout(400);
      }
      expect(seen.size, `run ${run} committed no steps`).toBeGreaterThan(0);

      const commits = new Map<number, number>();
      for (const line of psql(
        `SELECT seq, floor(extract(epoch from finished_at)*1000)::bigint FROM task_steps` +
          ` WHERE task_id = '${taskId}'::uuid AND state IN ('succeeded', 'failed', 'outcome_unknown')`,
      ).split("\n")) {
        const [seq, when] = line.split("|");
        commits.set(Number(seq), Number(when));
      }
      for (const [seq, hostMs] of seen) {
        const committed = commits.get(seq);
        if (committed !== undefined) samples.push(hostMs - (committed + offset));
      }
      if (timedOut) throw new Error(`run ${run} (${taskId}) never terminalized within its 300s window`);
    }
    expect(samples.length, "fewer than 100 step-commit samples collected").toBeGreaterThanOrEqual(100);

    const sorted = [...samples].sort((a, b) => a - b);
    const p95 = sorted[Math.ceil(0.95 * sorted.length) - 1];
    expect(sorted[0], "negative freshness sample — host/DB clocks misaligned").toBeGreaterThan(-1000);
    expect(p95, `p95 freshness ${p95} ms over ${sorted.length} samples`).toBeLessThanOrEqual(2500);
  } finally {
    runSeed(["script", "tracer_customer"]);
  }
});
