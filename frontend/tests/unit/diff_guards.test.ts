// [TC-1.6] / [TC-10.4] — branch-diff static gates against base 58e14d6 (QA §3.1, §3.10).
// These are characterization/gate tests: they assert the branch diff vs. the base stays inside
// the modernization's promised surface (styles/classes only — no colors outside tokens.css, no
// inline styles in product source, no module-wiring or lockfile churn, zero hunks on
// pre-existing test/QA files). A hit fails the build, never a review note (AC-33, NFR-19, NFR-24).
import { spawnSync } from "node:child_process";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd; git commands run from the repo root.
const ROOT = path.resolve(process.cwd(), "..");
const BASE = "58e14d6";

function git(args: string[]): { status: number; stdout: string; stderr: string } {
  const r = spawnSync("git", args, { cwd: ROOT, encoding: "utf8" });
  // A diff of an empty range exits 0 with empty stdout — expected, never fatal here.
  return { status: r.status ?? -1, stdout: r.stdout ?? "", stderr: r.stderr ?? "" };
}

/** Split `git diff` output into per-file sections; returns { new, old, addedLines }. */
function parseDiff(diff: string): { old: string; new: string; addedLines: string[] }[] {
  const sections = diff.split(/^diff --git /m).slice(1);
  return sections.map((section) => {
    const header = section.split("\n", 1)[0]!;
    // Header form: "a/<old> b/<new>" — take the b-path greedily from the last " b/" split point.
    const m = header.match(/ b\/(.+)$/);
    const newPath = m ? m[1]! : header;
    const oldPath = newPath; // rename detection is out of scope: no renames are expected on this branch
    const addedLines = section
      .split("\n")
      .filter((line) => line.startsWith("+") && !line.startsWith("+++"));
    return { old: oldPath, new: newPath, addedLines };
  });
}

const HEX = /#[0-9a-fA-F]{3,8}(?![0-9a-zA-Z-])/;
const RGB = /\brgba?\(/;
const HSL = /\bhsla?\(/;
const STYLE_ATTR = /style\s*=/;

describe("[TC-1.6] branch-diff static greps vs 58e14d6", () => {
  // Working tree vs base. Untracked scratch (reports/pw-s1.json, .playwright-mcp/, test-results/)
  // never appears in `git diff` — expected; the gate is about tracked changes.
  const files = parseDiff(git(["diff", BASE, "--"]).stdout);

  test("(a) no raw hex/rgb/hsl colors added to frontend/src outside tokens.css", () => {
    const hits: string[] = [];
    for (const f of files) {
      if (!f.new.startsWith("frontend/src/")) continue;
      if (f.new === "frontend/src/styles/tokens.css") continue; // the one sanctioned color source
      for (const line of f.addedLines) {
        for (const re of [HEX, RGB, HSL]) {
          const m = line.match(re);
          if (m) hits.push(`${f.new}: ${m[0]}`);
        }
      }
    }
    expect(hits, `raw colors added outside tokens.css: [${hits.join(", ")}]`).toEqual([]);
  });

  test("(b) no inline style= attributes added under frontend/src", () => {
    // RULING: scoped to product source frontend/src/** — the branch diff legitimately carries
    // test fixtures asserting styles and mock_app templates; the QA intent is inline styles in
    // console product code (which the CSP would runtime-block anyway).
    const hits: string[] = [];
    for (const f of files) {
      if (!f.new.startsWith("frontend/src/")) continue;
      for (const line of f.addedLines) {
        if (STYLE_ATTR.test(line)) hits.push(`${f.new}: ${line.trim()}`);
      }
    }
    expect(hits, `inline styles added in product source: [${hits.join(", ")}]`).toEqual([]);
  });

  test("(c) no module-wiring files changed (route.ts / middleware.ts / next.config.*)", () => {
    const wiring = /(^|\/)(route\.ts|middleware\.ts)$|next\.config\./;
    const hits = files.filter((f) => wiring.test(f.old) || wiring.test(f.new)).map((f) => f.new);
    expect(hits, `module wiring files touched by the branch: [${hits.join(", ")}]`).toEqual([]);
  });

  test("(d) no dependency manifests changed (package-lock.json / uv.lock / pyproject.toml)", () => {
    const names = git(["diff", BASE, "--name-only"]).stdout.split("\n").filter(Boolean);
    const hits = names.filter((n) => /(^|\/)(package-lock\.json|uv\.lock|pyproject\.toml)$/.test(n));
    expect(hits, `dependency manifests changed: [${hits.join(", ")}]`).toEqual([]);
  });
});

describe("[TC-10.4] zero churn on pre-existing test/QA files", () => {
  // New files under tests/ and docs/qa/ are allowed (ruling 4 in the use-case doc); hunks on
  // files that already exist at the base are not. The current branch's only additions there —
  // tests/tooling/test_tc_assignment_completeness.py and docs/qa/ui-modernization_test_cases.md
  // — are new-file-only, which keeps this gate green.
  test("every tests/ and docs/qa/ path in the diff is new at 58e14d6 (no hunks on existing files)", () => {
    const diffed = parseDiff(git(["diff", BASE, "--", "tests/", "docs/qa/"]).stdout);
    const preexisting: string[] = [];
    // Decision 2026-11-25 (user, S9 closure): exact-path exception for the SP plugin's si15 leak drain.
    const decidedExceptions = ["tests/fixtures/plugins/scripts.py"];
    for (const f of diffed) {
      for (const p of [...new Set([f.old, f.new])]) {
        if (decidedExceptions.includes(p)) continue;
        if (git(["cat-file", "-e", `${BASE}:${p}`]).status === 0) preexisting.push(p);
      }
    }
    expect(
      preexisting,
      `diff hunks on files that exist at ${BASE} (freeze forbids modification, additions only): [${preexisting.join(", ")}]`,
    ).toEqual([]);
  });

  test("lockfiles are untouched by the branch", () => {
    const out = git(["diff", BASE, "--name-only", "--", "package-lock.json", "uv.lock", "frontend/package-lock.json"]).stdout.trim();
    expect(out, `lockfile diffs present: ${out}`).toBe("");
  });
});
