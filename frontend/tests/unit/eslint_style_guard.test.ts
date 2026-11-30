// [TC-12.6] — mirrors the existing eslint_guard.test.ts / fixtures/DangerousFixture.tsx pattern
// (QA §3.12, UC-12-E1): ESLint must refuse a JSX `style` attribute via the NEW no-restricted-syntax
// selector in frontend/eslint.config.mjs. The fixture is linted with ignore:false because it is
// excluded from the product walk on purpose; the product source walk must pass the same gate; and
// the EXISTING guard test/fixture files must stay byte-identical to the 58e14d6 blobs (NFR-24 —
// mirror, never modify). ci-first-green: the check no longer shells out to git (the base commit is
// absent from depth-1 CI clones); it compares sha256 values pinned inline, taken at authoring from
// `git cat-file -p 58e14d6:<path> | shasum -a 256` and equal to the working-tree files. 58e14d6
// appears below only as provenance text, never as git input.
import { ESLint } from "eslint";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd (`npm --prefix frontend run test`)
const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(FRONTEND, "..");

// Provenance: sha256 of the blobs at 58e14d6 (verified equal to the working-tree files at authoring).
const PINNED_SHA256: Record<string, string> = {
  "frontend/tests/unit/eslint_guard.test.ts": "0c055a17577844c39a1d7a9e42cf005c3008a2a65a35339e4e4b20da74bd47ff",
  "frontend/tests/unit/fixtures/DangerousFixture.tsx": "cdce2082edf25981cefb013da4880f15331061ef176592ad5c4f804b4195e5f8",
};

const sha256 = (b: Buffer): string => createHash("sha256").update(b).digest("hex");

/** Paths whose raw-byte sha256 (as returned by `read`) differs from the pinned value. */
function pinMismatches(read: (rel: string) => Buffer): string[] {
  return Object.entries(PINNED_SHA256)
    .filter(([rel, want]) => sha256(read(rel)) !== want)
    .map(([rel]) => rel);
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

  test("the existing guard test and fixture files match the sha256 pinned from the 58e14d6 blobs (mirror, never modify)", () => {
    const mismatched = pinMismatches((rel) => fs.readFileSync(path.join(ROOT, rel)));
    expect(mismatched, "the existing guard must stay untouched; diverging files").toEqual([]);
  });

  test("(fixture) the pin is live: a one-byte tamper of either file is detected", () => {
    // Independent of the pin-match test: whatever the disk state, appending a byte must add the
    // tampered path to the mismatch set (so a pre-tampered file cannot make this test co-fail).
    const onDisk = (rel: string): Buffer => fs.readFileSync(path.join(ROOT, rel));
    const baseline = pinMismatches(onDisk);
    for (const target of Object.keys(PINNED_SHA256)) {
      const tampered = pinMismatches((rel) =>
        rel === target ? Buffer.concat([onDisk(rel), Buffer.from([0x20])]) : onDisk(rel),
      );
      expect(tampered).toContain(target);
      expect(new Set(tampered)).toEqual(new Set([...baseline, target]));
    }
  });
});
