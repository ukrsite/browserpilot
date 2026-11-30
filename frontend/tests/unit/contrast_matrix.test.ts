// [TC-10.2] / [TC-10.5] — mistral-redesign S1 carriers (QA rows TC-10.2, TC-10.5).
// TC-10.2: the six-hue contrast matrix runs through frontend/tests/tools/contrast_matrix.mjs as a
//   CLI (the tool is stdlib-only; it is spawned, not imported, so no .mjs module crosses the tsc
//   boundary). The artifact it writes here (reports/mistral-contrast-matrix.json) is the
//   machine-readable record QA names; the COMMITTED copy under docs/design/mistral-redesign/ is
//   placed by the gate run, not from inside a test (this slice may not write docs artifacts).
//   Red at base: the graphite registry has no violet/proposed/faint tokens and the paper ground
//   does not exist, so the matrix fails and --bg luminance is ~0.01.
// TC-10.5: governance-drift check — single token source, the design.md supersession record, and
//   the tone-landing completeness over format.ts.
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd (`npm --prefix frontend run test`)
const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(process.cwd(), "..");
const TOKENS = path.join(FRONTEND, "src", "styles", "tokens.css");
const TOOL = path.join(FRONTEND, "tests", "tools", "contrast_matrix.mjs");
const DESIGN_MD = path.join(ROOT, ".claude", "rules", "design.md");

type Pair = { id: string; pass: boolean; mechanism: string; threshold: number | null; ratio?: number };
type Artifact = {
  surfaces: { bg: { rgb: number[]; luminance: number } | null; surface: { rgb: number[]; luminance: number } | null };
  pairs: Pair[];
  stats: Record<string, { declared: string; rgb: number[]; L: number; C: number; H: number; luminance: number }>;
  missingTokens: string[];
  namedRisks: Record<string, unknown[]>;
  allPass: boolean;
  failures: string[];
};

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "mistral-contrast-"));

/** Run the CLI over a tokens file; exit 1 is the ordinary FAIL signal — artifact read either way. */
function runTool(tokensFile: string, outName: string): Artifact {
  const outFile = path.join(TMP, outName);
  try {
    execFileSync("node", [TOOL, "--tokens", tokensFile, "--out", outFile], { stdio: "pipe" });
  } catch (err) {
    const status = (err as { status?: number }).status;
    if (status !== 1) throw err; // exit 2 (usage/parse) is a carrier bug, not a matrix failure
  }
  return JSON.parse(fs.readFileSync(outFile, "utf8")) as Artifact;
}
const runFixture = (css: string, outName: string): Artifact => {
  const file = path.join(TMP, `${outName}.tokens.css`);
  fs.writeFileSync(file, css);
  return runTool(file, outName);
};

// Synthetic light-theme fixtures proving the Condition-8 fallback rule mechanically (QA: "the
// fallback rule is asserted by the matrix artifact itself"). The warn family sits exactly in the
// fallback band — 3.0 <= hue-as-text < 4.5 (too light for direct text, loud enough as UI) — so
// the pair passes iff its -on ink partner clears 4.5 on the same background. These legs exercise
// the TEST-SIDE TOOL, not product code: green at authoring by design — characterization.
const FIXTURE_HUES = `
  --state-ok: oklch(0.45 0.10 175); --state-ok-on: oklch(0.18 0.02 175); --state-ok-tint: oklch(0.96 0.015 175);
  --state-err: oklch(0.45 0.12 25); --state-err-on: oklch(0.18 0.02 25); --state-err-tint: oklch(0.96 0.02 25);
  --state-info: oklch(0.45 0.10 240); --state-info-on: oklch(0.18 0.02 240); --state-info-tint: oklch(0.96 0.015 240);
  --state-neutral: oklch(0.45 0.005 260); --state-neutral-on: oklch(0.18 0 0); --state-neutral-tint: oklch(0.96 0 0);
  --state-violet: oklch(0.45 0.12 300); --state-violet-on: oklch(0.18 0.02 300); --state-violet-tint: oklch(0.96 0.015 300);
  --state-proposed: var(--state-violet); --state-proposed-on: var(--state-violet-on); --state-proposed-tint: var(--state-violet-tint);
`;
const fixture = (warnOn: string): string => `:root {
  --bg: oklch(0.98 0.005 85); --surface: white;
  --on-surface: oklch(0.17 0.005 85); --on-surface-muted: oklch(0 0 0 / 0.6); --on-surface-faint: oklch(0.6 0 0);
  --state-warn: oklch(0.6 0.13 70); --state-warn-on: ${warnOn}; --state-warn-tint: oklch(0.95 0.03 70);
  ${FIXTURE_HUES}
}`;

describe("[TC-10.2] six-hue contrast matrix (QA pair set, Condition-8 fallback rule)", () => {
  test("the shipped tokens.css clears every matrix pair", () => {
    const artifact = runTool(TOKENS, "real.json");
    // RED at base: the graphite registry lacks --state-violet*/--state-proposed*/--on-surface-faint
    // (token-missing pairs) — the full mistral palette is the pass condition.
    expect(
      artifact.failures,
      `contrast matrix failures: [${artifact.failures.join(", ")}]; missing: [${artifact.missingTokens.join(", ")}]`,
    ).toEqual([]);
    expect(artifact.allPass, "all matrix pairs must pass").toBe(true);
  });

  test("paper ground: bg is a paper-luminance surface and the content surface is pure white", () => {
    const artifact = runTool(TOKENS, "real-ground.json");
    expect(artifact.surfaces.bg, "--bg must resolve to a color").not.toBeNull();
    expect(artifact.surfaces.bg!.luminance, "paper ground: WCAG luminance of --bg >= 0.9").toBeGreaterThanOrEqual(0.9);
    expect(artifact.surfaces.surface, "--surface must resolve to a color").not.toBeNull();
    expect(artifact.surfaces.surface!.rgb, "raised/content surface is white").toEqual([255, 255, 255]);
  });

  test("named risk pairs are recorded in the artifact (amber-as-text, violet-on-tint)", () => {
    // characterization: structural contract of the artifact (green at base too — the scan legs of
    // the first test carry the red).
    const artifact = runTool(TOKENS, "real-risks.json");
    expect(artifact.namedRisks.amberAsText).toHaveLength(3);
    expect(artifact.namedRisks.violetOnTint).toHaveLength(1);
    expect(artifact.pairs.some((p) => p.id.startsWith("state.proposed.")), "proposed aliases recorded via var-chain").toBe(false);
  });

  test("Condition-8 fallback: a hue in the 3.0-4.5 band passes as text iff its -on partner clears 4.5", () => {
    const ok = runFixture(fixture("oklch(0.18 0.03 70)"), "fallback-ok.json");
    expect(ok.allPass, `fallback-pass fixture must pass: [${ok.failures.join(", ")}]`).toBe(true);
    const warnText = ok.pairs.filter((p) => p.id.startsWith("state.warn.text-on-"));
    expect(warnText).toHaveLength(3);
    for (const p of warnText) {
      expect(p.mechanism, `${p.id}: mid-band amber resolves via the -on ink partner`).toContain("condition-8-fallback");
      expect(p.pass).toBe(true);
    }
  });

  test("Condition-8 negative: the same band FAILS when the -on partner also misses 4.5", () => {
    const bad = runFixture(fixture("oklch(0.97 0 0)"), "fallback-bad.json");
    expect(bad.allPass, "a light -on partner cannot rescue mid-band amber").toBe(false);
    expect(bad.failures).toContain("state.warn.text-on-bg");
    expect(bad.failures).toContain("state.warn.on-text-on-bg");
    // UI pairs must still pass (the band is >= 3.0 by construction) — the fallback failure is
    // about TEXT, never about silencing the hue entirely.
    expect(bad.pairs.find((p) => p.id === "state.warn.ui-on-bg")!.pass).toBe(true);
  });

  test("tool math anchors: black/white extremes via the artifact stats", () => {
    const a = runFixture(`:root { --probe-black: oklch(0 0 0); --probe-white: oklch(1 0 0);
  --bg: oklch(0 0 0); --surface: white; }`, "math.json");
    expect(a.stats["--probe-black"].luminance).toBe(0);
    expect(a.stats["--probe-white"].luminance).toBe(1);
    expect(a.stats["--probe-white"].rgb).toEqual([255, 255, 255]);
    expect(a.stats["--probe-black"].rgb).toEqual([0, 0, 0]);
    // a mid oklch lands in browser-comparable 8-bit space; hex/rgb inputs also reach stats
    const mixed = runFixture(`:root { --probe-hex: #ffffff; --probe-rgb: rgb(0 128 0); --bg: white; --surface: white; }`, "mixed.json");
    expect(mixed.stats["--probe-hex"].rgb).toEqual([255, 255, 255]);
    expect(mixed.stats["--probe-rgb"].rgb[1]).toBe(128);
  });

  test("--state-proposed resolves through the var alias to exactly the violet value", () => {
    const ok = runFixture(fixture("oklch(0.18 0.03 70)"), "alias.json");
    expect(ok.stats["--state-proposed"].rgb).toEqual(ok.stats["--state-violet"].rgb);
    const real = runTool(TOKENS, "alias-real.json");
    const violet = real.stats["--state-violet"];
    const proposed = real.stats["--state-proposed"];
    expect(proposed, "RED at base: --state-proposed must exist and alias --state-violet").toBeDefined();
    expect(violet, "RED at base: --state-violet must exist").toBeDefined();
    expect(proposed!.rgb).toEqual(violet!.rgb);
  });
});

describe("[TC-10.5] governance drift: one token source, supersession record, tone landing", () => {
  test("exactly one tokens.css, imported first by globals.css (single-source hold)", () => {
    // characterization: this governance fact holds at base (ui-m TC-12.7 established it); TC-10.5
    // re-anchors it as a mistral-era gate so a redesign diff cannot silently move the source.
    const found: string[] = [];
    const skip = new Set(["node_modules", ".next"]);
    const walk = (dir: string): void => {
      for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
        if (e.isDirectory() && !skip.has(e.name)) walk(path.join(dir, e.name));
        else if (e.name === "tokens.css") found.push(path.join(dir, e.name));
      }
    };
    walk(FRONTEND);
    expect(found.map((f) => path.relative(FRONTEND, f))).toEqual([path.join("src", "styles", "tokens.css")]);
    const globals = fs.readFileSync(path.join(FRONTEND, "src", "app", "globals.css"), "utf8");
    expect(globals.trimStart().startsWith('@import "../styles/tokens.css";'), "tokens.css import is globals.css's first code line").toBe(true);
  });

  test("design.md amendment records the supersession of the monochrome/dense-console clauses", () => {
    // RED at base: .claude/rules/design.md still states the functional-monochrome direction with no
    // mistral-redesign supersession record (the amendment is an implementation-slice deliverable).
    const design = fs.readFileSync(DESIGN_MD, "utf8");
    expect(design, "design.md must carry a mistral-redesign supersession record (Decisions 1-2)").toMatch(/mistral-redesign/i);
    expect(design).toMatch(/superse/i);
  });

  test("every Tone key in format.ts has a live class consumer (no dead tone)", () => {
    // characterization at base (all five graphite tones are consumed); after the redesign a sixth
    // ("proposed") must land with its rail/badge consumers or this guard fails — tone landing.
    const srcDir = path.join(FRONTEND, "src");
    const format = fs.readFileSync(path.join(srcDir, "lib", "format.ts"), "utf8");
    const toneMatch = /export type Tone =([^;]+);/.exec(format);
    expect(toneMatch, "format.ts must declare the Tone union").not.toBeNull();
    const tones = [...toneMatch![1]!.matchAll(/"([\w-]+)"/g)].map((m) => m[1]!);
    expect(tones.length).toBeGreaterThanOrEqual(5);
    const css = fs.readFileSync(path.join(srcDir, "app", "globals.css"), "utf8");
    const dead: string[] = [];
    for (const tone of tones) {
      if (!new RegExp(`(rail|badge)-${tone}\\b`).test(css) && !new RegExp(`rail-${tone}|badge-${tone}`).test(fs.readFileSync(path.join(srcDir, "components", "StepTimeline.tsx"), "utf8"))) {
        dead.push(tone);
      }
    }
    expect(dead, `tone keys with no CSS/component consumer: [${dead.join(", ")}]`).toEqual([]);
    // STATUS_TONE/APPROVAL_TONE map only onto declared Tone keys (no undeclared tone):
    const mapsText = /STATUS_TONE[\s\S]*?\n};/.exec(format)![0] + /APPROVAL_TONE[\s\S]*?\n};/.exec(format)![0];
    const mapped = [...mapsText.matchAll(/:\s*"([\w-]+)"/g)].map((m) => m[1]!);
    const unknown = mapped.filter((t) => !tones.includes(t));
    expect(unknown, `map values not in the Tone union: [${unknown.join(", ")}]`).toEqual([]);
  });

  test("no parallel CSS pipeline or second token surface exists in the working tree", () => {
    // ci-first-green re-anchor: scans tracked + untracked-not-ignored files under frontend/ instead
    // of a diff against a feature-base commit (absent in a depth-1 CI clone). Fail-closed git call.
    const offenders = parallelPipelineOffenders(worktreeFrontendPaths());
    expect(offenders, `parallel CSS/token-surface files in the working tree: [${offenders.join(", ")}]`).toEqual([]);
  });

  test("(fixture) the pipeline classifier refuses planted configs", () => {
    for (const planted of [
      "frontend/postcss.config.mjs",
      "frontend/tailwind.config.ts",
      "frontend/src/styles/tokens.dark.css",
      "frontend/src/app/x.scss",
    ]) {
      expect(parallelPipelineOffenders([planted]), planted).toEqual([planted]);
    }
    expect(parallelPipelineOffenders(["frontend/src/styles/tokens.css"])).toEqual([]);
  });
});

/** Tracked + untracked-not-ignored paths under frontend/. Fail-closed: non-zero git status or a
 *  listing missing the known anchors throws. */
function worktreeFrontendPaths(): string[] {
  const r = spawnSync("git", ["ls-files", "-co", "--exclude-standard", "-z", "--", "frontend"], {
    cwd: ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024,
  });
  expect(r.status, `git ls-files failed (status ${r.status}): ${r.stderr}`).toBe(0);
  const files = r.stdout.split("\0").filter((f) => f.length > 0);
  expect(files, "listing must contain the tokens.css anchor").toContain("frontend/src/styles/tokens.css");
  expect(files, "listing must contain the package.json anchor").toContain("frontend/package.json");
  return files;
}

/** Pure: paths that form a parallel CSS pipeline or second token surface (exactly frontend/src/styles/tokens.css is allowed). */
function parallelPipelineOffenders(paths: string[]): string[] {
  return paths.filter(
    (f) =>
      f !== "frontend/src/styles/tokens.css" &&
      /tailwind\.config\.|postcss\.config\.|\.postcssrc|\.(scss|sass)$|^tokens.*\.css$/.test(path.basename(f)),
  );
}
