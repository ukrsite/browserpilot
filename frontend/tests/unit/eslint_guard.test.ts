// [TC-C.12] — the lint gate is load-bearing, so it is proven from inside the test suite: ESLint
// must reject the seeded dangerouslySetInnerHTML fixture on disk (react/no-danger as error —
// "a seeded dangerouslySetInnerHTML makes lint fail", proved here with ignore:false because the
// fixture is excluded from the product walk by design) and every NEXT_PUBLIC_* reference except
// NEXT_PUBLIC_API_ORIGIN.
import { ESLint } from "eslint";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd (`npm --prefix frontend run test`)
const FRONTEND = path.resolve(process.cwd());

async function messagesFor(code: string, filePath: string): Promise<(string | null)[]> {
  const eslint = new ESLint({ cwd: FRONTEND });
  const [result] = await eslint.lintText(code, { filePath });
  return (result?.messages ?? []).map((m) => m.ruleId);
}

describe("[TC-C.12] react/no-danger", () => {
  test("linting the seeded dangerouslySetInnerHTML fixture fails", async () => {
    const eslint = new ESLint({ cwd: FRONTEND, ignore: false });
    const results = await eslint.lintFiles(["tests/unit/fixtures/DangerousFixture.tsx"]);
    expect(results).toHaveLength(1);
    const hits = results[0].messages.filter((m) => m.ruleId === "react/no-danger" && m.severity === 2);
    expect(hits.length).toBeGreaterThanOrEqual(1);
    expect(results[0].errorCount).toBeGreaterThan(0);
  });

  test("the product source tree itself passes the same gate", async () => {
    const eslint = new ESLint({ cwd: FRONTEND });
    const results = await eslint.lintFiles(["src/**/*.tsx"]);
    const hits = results.flatMap((r) => r.messages).filter((m) => m.ruleId === "react/no-danger");
    expect(hits).toEqual([]);
  });
});

describe("[TC-C.12] NEXT_PUBLIC_* surface", () => {
  test("NEXT_PUBLIC_API_ORIGIN is the only env name that passes", async () => {
    expect(await messagesFor("const u = process.env.NEXT_PUBLIC_API_ORIGIN; export { u };", "probe.ts")).not.toContain("no-restricted-syntax");
  });

  test("any other NEXT_PUBLIC_* name is refused", async () => {
    expect(await messagesFor("const u = process.env.NEXT_PUBLIC_API_TOKEN; export { u };", "probe.ts")).toContain("no-restricted-syntax");
  });
});
