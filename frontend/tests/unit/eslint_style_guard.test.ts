// [TC-12.6] — mirrors the existing eslint_guard.test.ts / fixtures/DangerousFixture.tsx pattern
// (QA §3.12, UC-12-E1): ESLint must refuse a JSX `style` attribute via the NEW no-restricted-syntax
// selector in frontend/eslint.config.mjs. The fixture is linted with ignore:false because it is
// excluded from the product walk on purpose; the product source walk must pass the same gate; and
// the EXISTING guard test/fixture files must be byte-identical to base 58e14d6 (NFR-24 — mirror,
// never modify).
import { ESLint } from "eslint";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd (`npm --prefix frontend run test`)
const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(FRONTEND, "..");
const BASE = "58e14d6";

function baseBlob(ref: string): string {
  const r = spawnSync("git", ["show", `${BASE}:${ref}`], { cwd: ROOT, encoding: "utf8" });
  expect(r.status, `git show ${BASE}:${ref} failed: ${r.stderr}`).toBe(0);
  return r.stdout;
}

describe("[TC-12.6] JSX style attribute is lint-refused", () => {
  test("linting the seeded style-attribute fixture fails with no-restricted-syntax", async () => {
    const eslint = new ESLint({ cwd: FRONTEND, ignore: false });
    const results = await eslint.lintFiles(["tests/unit/fixtures/StyleFixture.tsx"]);
    expect(results).toHaveLength(1);
    const hits = results[0].messages.filter((m) => m.ruleId === "no-restricted-syntax" && m.severity === 2);
    expect(hits.length, "the no-restricted-syntax JSX-style selector did not fire on the fixture").toBeGreaterThanOrEqual(1);
    expect(results[0].errorCount).toBeGreaterThan(0);
  });

  test("the product source walk reports no style-related no-restricted-syntax hits", async () => {
    const eslint = new ESLint({ cwd: FRONTEND });
    const results = await eslint.lintFiles(["src/**/*.tsx"]);
    // Filter to the style selector only: the pre-existing NEXT_PUBLIC_* selector shares the rule
    // and its message mentions neither "style" nor "inline".
    const hits = results
      .flatMap((r) => r.messages)
      .filter((m) => m.ruleId === "no-restricted-syntax" && /style|inline/i.test(m.message));
    expect(hits.map((m) => m.message)).toEqual([]);
  });

  test("the existing guard test and fixture files are byte-identical to the base (mirror, never modify)", () => {
    for (const rel of ["frontend/tests/unit/eslint_guard.test.ts", "frontend/tests/unit/fixtures/DangerousFixture.tsx"]) {
      const onDisk = fs.readFileSync(path.join(ROOT, rel), "utf8");
      expect(onDisk, `${rel} diverges from ${BASE} — the existing guard must stay untouched`).toBe(baseBlob(rel));
    }
  });
});
