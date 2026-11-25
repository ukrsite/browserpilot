// [TC-11.4] / [TC-11.6] — branch-diff scope and re-anchoring integrity gates against base 726ed3f.
// A hit fails the build, never a review note (NFR-25, NFR-27, AC-41, AC-44, FR-94).
import { execFileSync } from "node:child_process";
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

const ROOT = path.resolve(process.cwd(), "..");
const BASE = "726ed3f";

function git(args: string[]): string {
  return execFileSync("git", args, { cwd: ROOT, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], maxBuffer: 64 * 1024 * 1024 });
}
const lines = (s: string): string[] => s.split("\n").map((l) => l.trim()).filter(Boolean);

const ALLOWED: RegExp[] = [
  /^frontend\//,
  /^mock_app\/src\/mock_app\/ui\/templates\/base\.html$/,
  /^docs\//,
  /^\.claude\/rules\/design\.md$/,
];
// Not product scope: the pipeline's own cross-session store (written at /merge-ready) and the
// developer's pre-existing local tooling debris (editor/harness config, browser-MCP captures,
// Playwright run output, per-directory harness scratch). None is product code; listed explicitly.
const TOOLING: RegExp[] = [
  /^\.claude\/instincts\.md$/,
  /^\.claude\/scratchpad\.md(\.bak)?$/,
  /^\.claude\/settings( copy)?\.json$/,
  /^\.claude\/statusline\.js$/,
  /^\.playwright-mcp\//,
  /^test-results\//,
  /^\.serena\//,
  /^(backend|frontend|frontend\/src)\/\.claude\//,
];
// Decision 2026-11-25 (user, S9 closure): the SP plugin's browser-context drain (si15 leak fix) is the one
// frozen fixture this branch changes. Exempt by exact path only; every other frozen path stays frozen.
const FROZEN_EXCEPTIONS: string[] = ["tests/fixtures/plugins/scripts.py"];
const outOfScope = (files: string[]): string[] =>
  files.filter(
    (f) => !ALLOWED.some((r) => r.test(f)) && !TOOLING.some((r) => r.test(f)) && !FROZEN_EXCEPTIONS.includes(f),
  );

describe("[TC-11.4] zero-diff scope guard vs 726ed3f", () => {
  test("[TC-11.4] tracked diff (commits + working tree) lies inside the allowed set", () => {
    expect(outOfScope(lines(git(["diff", BASE, "--name-only"])))).toEqual([]);
  });

  test("[TC-11.4] untracked files lie inside the allowed set", () => {
    expect(outOfScope(lines(git(["ls-files", "--others", "--exclude-standard"])))).toEqual([]);
  });

  const EMPTY: string[] = [
    "frontend/src/middleware.ts",
    "frontend/src/lib/session.ts",
    "frontend/src/lib/csrf.ts",
    "backend",
    "config/profiles.yaml",
    ":(glob)docker-compose*.yml",
    ".env.example",
    "tests/fixtures",
    "tests/mock_app",
    "frontend/package-lock.json",
    "uv.lock",
    ":(glob)**/pyproject.toml",
    "docs/plans/browserpilot-mvp_tc_assignment.md",
    "docs/plans/ui-modernization_tc_assignment.md",
  ];
  for (const p of EMPTY) {
    test(`[TC-11.4] empty diff: ${p}`, () => {
      expect(lines(git(["diff", BASE, "--name-only", "--", p])).filter((f) => !FROZEN_EXCEPTIONS.includes(f))).toEqual([]);
      const untracked = lines(git(["ls-files", "--others", "--exclude-standard", "--", p])).filter(
        (f) => !TOOLING.some((r) => r.test(f)),
      );
      expect(untracked).toEqual([]);
    });
  }
});

/** Net `expect(` lines lost going from base text to current text (positive = lost). */
export function lostExpects(baseText: string, curText: string): number {
  const n = (t: string): number => t.split("\n").filter((l) => /\bexpect\(/.test(l)).length;
  return Math.max(0, n(baseText) - n(curText));
}

describe("[TC-11.6] re-anchoring integrity sweep", () => {
  test("[TC-11.6] detector flips on a deleted expect( line in a scratch copy", () => {
    const base = 'test("a", () => {\n  expect(a).toBe(1);\n  expect(b).toBe(2);\n});\n';
    expect(lostExpects(base, base)).toBe(0);
    expect(lostExpects(base, base.replace("  expect(b).toBe(2);\n", ""))).toBe(1);
    expect(lostExpects(base, base.replace("expect(b).toBe(2)", "expect(b).toBe(3)"))).toBe(0);
  });

  test("[TC-11.6] no changed e2e spec lost net expect( lines vs 726ed3f", () => {
    const changed = lines(git(["diff", BASE, "--name-only", "--", "frontend/tests/e2e"])).filter(
      (f) => /\/(mistral_|modernization_)[^/]*\.spec\.ts$/.test(f) || /\.spec\.ts$/.test(f),
    );
    expect(changed.length).toBeGreaterThan(0);
    const lost: string[] = [];
    for (const f of changed) {
      let base = "";
      try {
        base = git(["show", `${BASE}:${f}`]);
      } catch {
        base = ""; // net-new file
      }
      const abs = path.join(ROOT, f);
      const cur = existsSync(abs) ? readFileSync(abs, "utf8") : "";
      const n = lostExpects(base, cur);
      if (n > 0) lost.push(`${f} (-${n})`);
    }
    expect(lost).toEqual([]);
  });

  test("[TC-11.6] top-level tests/ has an empty diff", () => {
    expect(lines(git(["diff", BASE, "--name-only", "--", "tests"])).filter((f) => !FROZEN_EXCEPTIONS.includes(f))).toEqual([]);
  });
});
