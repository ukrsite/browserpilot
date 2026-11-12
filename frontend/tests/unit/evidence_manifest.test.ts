// ui-modernization S8 (TC-12.2): the visual-evidence manifest is checked mechanically against the
// capture matrix before the gate can pass — a missing capture means AC-31 is unmet (QA §3.12).
// The file list here is the single canonical restatement of the TC-12.1 matrix: 8 console routes x
// {1280, 375} + 7 mock pages x {1280} = 23 captures per set, 46 before+after (erratum 2026-11-11:
// mock login is NOT a capture cell — the console /login capture is the login-page evidence).
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const REPO = path.resolve(process.cwd(), "..");
const DOCS = path.join(REPO, "docs", "design", "ui-modernization");
const MANIFEST = path.join(DOCS, "manifest.json");

const CONSOLE_SLUGS = [
  "login",
  "tasks",
  "tasks_new",
  "task_detail",
  "task_verification",
  "approvals",
  "approval_detail",
  "audit",
];
const CONSOLE_WIDTHS = [1280, 375];
const MOCK_SLUGS = [
  "mock_dashboard",
  "mock_customers",
  "mock_customers_detail",
  "mock_jobs",
  "mock_jobs_detail",
  "mock_invoices",
  "mock_invoices_detail",
];

function expectedSet(set: string): string[] {
  return [
    ...CONSOLE_SLUGS.flatMap((slug) => CONSOLE_WIDTHS.map((w) => `${set}/${slug}-${w}.png`)),
    ...MOCK_SLUGS.map((slug) => `${set}/${slug}-1280.png`),
  ];
}

interface Manifest {
  sets?: Record<string, string[]>;
  matrix?: { captures_per_set?: number };
}

function loadManifest(): Manifest {
  expect(existsSync(MANIFEST), `missing ${path.relative(REPO, MANIFEST)} — run capture_evidence.mjs`).toBe(true);
  return JSON.parse(readFileSync(MANIFEST, "utf8")) as Manifest;
}

describe("evidence manifest [TC-12.2]", () => {
  const manifest = loadManifest();

  it("lists exactly 23 paths per set (46 before+after), no extras, no gaps", () => {
    const sets = manifest.sets ?? {};
    expect(Object.keys(sets).sort()).toEqual(["after", "before"]);
    expect(manifest.matrix?.captures_per_set).toBe(23);
    for (const set of ["before", "after"]) {
      const paths = sets[set] ?? [];
      expect(paths.length, `${set}: manifest length must be EXACTLY the matrix size (23)`).toBe(23);
      expect([...paths].sort(), `${set}: path set mismatch vs the capture matrix`).toEqual(
        [...expectedSet(set)].sort()
      );
      expect(new Set(paths).size, `${set}: duplicate manifest entries`).toBe(paths.length);
    }
    const all = [...(sets.before ?? []), ...(sets.after ?? [])];
    expect(new Set(all).size, "46 paths must be pairwise distinct across sets").toBe(46);
  });

  it("every manifest path exists on disk", () => {
    const sets = manifest.sets ?? {};
    const missing = Object.entries(sets)
      .flatMap(([set, paths]) => (paths ?? []).map((p) => [set, p] as const))
      .filter(([, p]) => !existsSync(path.join(DOCS, p)))
      .map(([set, p]) => `${set}: ${p}`);
    expect(missing, `missing captures (AC-31 unmet):\n${missing.join("\n")}`).toEqual([]);
  });
});
