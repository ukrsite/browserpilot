// [TC-2.5] / [TC-2.6] — mistral-redesign S1 carriers (QA rows TC-2.5, TC-2.6; UC-2-EC1/EC2).
// TC-2.5 state-color purity, build-time over the working tree (ci-first-green re-anchor: the
//   former `git diff <feature base>` leg needed a base commit that a depth-1 CI clone lacks, so the
//   literal scan now covers every line of every tracked-or-untracked-not-ignored file under
//   frontend/src — a superset of the old added-lines scan, with no history dependency):
//   (a) every state hue in tokens.css is declared in oklch and lands inside one of six declared
//       hue bands (or is achromatic, for neutral), proven through the contrast tool's artifact
//       `stats` (the tool is spawned as a CLI — no .mjs crosses the tsc boundary; allowJs:false);
//   (b) the mistral brand orange-red band [10,70) belongs to the FAILURE hue only — as a token
//       family it is --state-err*, and no source line in the working tree contains an orange-red literal
//       (that leg parses literals with a local hex/rgb → oklch helper, identical math to the tool);
//   (c) every --state-err usage site sits on a failure/error selector — coral never on non-failure UI.
//   The hue BANDS are a test-side declaration: the plan names the hues (teal/amber/coral/azure/
//   slate/violet), not numeric bands, so this file is the machine-readable band contract.
//   Capture-artifact palette scans (the "and captures" clause) belong to the S9 evidence manifest
//   (captures only exist after S9's runs) — deferred there, noted in the slice report.
// TC-2.6 theme machinery: zero `prefers-color-scheme` / `data-theme` / dark selectors anywhere in
//   served CSS or frontend source — paper is the ONLY theme (Decision 1). Green at base by
//   construction: it is a non-regression guard, marked characterization below.
import { execFileSync, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { describe, expect, test } from "vitest";

const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(FRONTEND, "..");
const TOKENS = path.join(FRONTEND, "src", "styles", "tokens.css");
const TOOL = path.join(FRONTEND, "tests", "tools", "contrast_matrix.mjs");

// Declared hue bands (degrees). neutral is the achromatic family: chroma must stay <= 0.02.
const BANDS: Record<"err" | "warn" | "ok" | "info" | "violet", readonly [number, number]> = {
  err: [10, 70], // coral — orange-red band; RESERVED for failure (role law)
  warn: [70, 110], // amber
  ok: [110, 200], // teal
  info: [200, 260], // azure
  violet: [260, 340], // proposed
};
const NEUTRAL_MAX_CHROMA = 0.02;
const CHROMATIC_FLOOR = 0.02; // below this a value is achromatic, no band applies

type TokenStat = { declared: string; rgb: number[]; L: number; C: number; H: number; luminance: number };
type Artifact = { stats: Record<string, TokenStat> };

const TMP = fs.mkdtempSync(path.join(os.tmpdir(), "mistral-purity-"));

/** Run the tool CLI over tokens.css; exit 1 is the ordinary matrix-FAIL signal, artifact read either way. */
function runRealTool(): Artifact {
  const outFile = path.join(TMP, "real.json");
  try {
    execFileSync("node", [TOOL, "--tokens", TOKENS, "--out", outFile], { stdio: "pipe" });
  } catch (err) {
    const status = (err as { status?: number }).status;
    if (status !== 1) throw err; // exit 2 (usage/parse) is a carrier bug, not a finding
  }
  return JSON.parse(fs.readFileSync(outFile, "utf8")) as Artifact;
}

// Local oklch math (same constants as the tool): used ONLY for literal strings found in scanned lines,
// where no token exists to go through the artifact.
function hexOrRgbTo255(text: string): number[] | null {
  const hex = /^#([0-9a-fA-F]{3,8})$/.exec(text.trim());
  if (hex) {
    let h = hex[1]!;
    if (h.length === 3 || h.length === 4) h = [...h].slice(0, h.length - (h.length % 3 ? 1 : 0)).map((c) => c + c).join("").slice(0, 6);
    if (h.length < 6) return null;
    return [0, 2, 4].map((i) => parseInt(h.slice(i, i + 2), 16));
  }
  const rgb = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/.exec(text.trim());
  if (rgb) return [+rgb[1]!, +rgb[2]!, +rgb[3]!];
  return null;
}
const DEG = Math.PI / 180;
function rgbToOklch(rgb255: number[]): { L: number; C: number; H: number } {
  const lin = rgb255.map((c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  });
  const l = Math.cbrt(0.4122214708 * lin[0]! + 0.5363325363 * lin[1]! + 0.0051845561 * lin[2]!);
  const m = Math.cbrt(0.2119034982 * lin[0]! + 0.6806995451 * lin[1]! + 0.1073969566 * lin[2]!);
  const s = Math.cbrt(0.0883024619 * lin[0]! + 0.2817188376 * lin[1]! + 0.6299787005 * lin[2]!);
  const L = 0.2104542553 * l + 0.793617785 * m - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.428592205 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.808675766 * s;
  return { L, C: Math.hypot(A, B), H: ((((Math.atan2(B, A) / DEG) % 360) + 360) % 360) };
}
function colorStats(rgb255: number[]): { C: number; H: number } {
  const { C, H } = rgbToOklch(rgb255);
  return { C, H };
}

function bandFor(H: number, C: number): string {
  if (C <= CHROMATIC_FLOOR) return "achromatic";
  for (const [name, [lo, hi]] of Object.entries(BANDS)) if (H >= lo && H < hi) return name;
  return H >= 340 ? "err(wrap)" : "out-of-band"; // 340-360/0-10 is red: outside every declared band
}

function listFiles(dir: string, skip = new Set(["node_modules", ".next"])): string[] {
  const out: string[] = [];
  if (!fs.existsSync(dir)) return out;
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.isDirectory()) {
      if (!skip.has(e.name)) out.push(...listFiles(path.join(dir, e.name), skip));
    } else out.push(path.join(dir, e.name));
  }
  return out;
}

const srcCssAndTs = () =>
  listFiles(path.join(FRONTEND, "src")).filter((f) => /\.(css|tsx?|jsx?)$/.test(f) && !f.endsWith(".d.ts"));

describe("[TC-2.5] state-color purity (diff-scoped, mechanical)", () => {
  test("(a) the six state hues are declared in oklch and land in their bands", () => {
    // RED at base: tokens.css is hex graphite — no oklch() declarations, no violet/proposed/faint.
    const { stats } = runRealTool();
    const tokensText = fs.readFileSync(TOKENS, "utf8");
    const problems: string[] = [];
    for (const fam of ["ok", "warn", "err", "info", "violet", "neutral"] as const) {
      const s = stats[`--state-${fam}`];
      if (!s) {
        problems.push(`--state-${fam}: missing token`);
        continue;
      }
      if (!/^oklch\(/.test(s.declared.trim())) {
        problems.push(`--state-${fam}: declared as ${s.declared} — must be an oklch() value`);
        continue;
      }
      if (fam === "neutral") {
        if (s.C > NEUTRAL_MAX_CHROMA) problems.push(`--state-${fam}: neutral must be achromatic (chroma ${s.C} > ${NEUTRAL_MAX_CHROMA})`);
      } else if (s.C <= CHROMATIC_FLOOR) {
        problems.push(`--state-${fam}: ${fam} must be chromatic (chroma ${s.C})`);
      } else {
        const [lo, hi] = BANDS[fam];
        if (s.H < lo || s.H >= hi) problems.push(`--state-${fam}: hue ${s.H} outside ${fam} band [${lo},${hi})`);
      }
    }
    // tints and -on partners of the chromatic families stay in-band or achromatic
    for (const fam of ["ok", "warn", "err", "info", "violet"] as const) {
      for (const suffix of ["-tint", "-on"] as const) {
        const name = `--state-${fam}${suffix}`;
        const s = stats[name];
        if (!s) {
          problems.push(`${name}: missing token`);
          continue;
        }
        if (!/^oklch\(/.test(s.declared.trim())) {
          problems.push(`${name}: declared as ${s.declared} — must be an oklch() value`);
          continue;
        }
        const [lo, hi] = BANDS[fam];
        if (s.C > CHROMATIC_FLOOR && (s.H < lo || s.H >= hi)) problems.push(`${name}: hue ${s.H} outside ${fam} band [${lo},${hi})`);
      }
    }
    // proposed ALIASES violet — declared text (var reference), not a parallel value
    const alias = new RegExp("--state-proposed\\s*:\\s*var\\(\\s*--state-violet\\s*\\)").test(tokensText);
    if (!alias) problems.push("--state-proposed: must be declared as var(--state-violet) (alias, no parallel value)");
    expect(problems, `hue-band violations:\n${problems.join("\n")}`).toEqual([]);
  });

  test("(b) coral is the ONLY orange-red family: no other chromatic value in [10,70)", () => {
    // Token scan via artifact stats — RED at base (the graphite -on/-tint partners are hex values
    // inside the band under names other than --state-err*, e.g. --accent #7fb3ff is azure-ish but
    // --on-accent #0b1220 wraps red 340-360 — band math decides; violations list is explicit).
    const { stats } = runRealTool();
    const offenders: string[] = [];
    for (const [name, s] of Object.entries(stats)) {
      if (s.declared.trim().startsWith("var(")) continue;
      const { C, H } = { C: s.C, H: s.H };
      if (C > CHROMATIC_FLOOR && H >= BANDS.err[0] && H < BANDS.err[1] && !name.startsWith("--state-err")) {
        offenders.push(`${name}: ${s.declared} (hue ${H}) is in the reserved failure band`);
      }
    }
    expect(offenders, `orange-red family values outside --state-err*:\n${offenders.join("\n")}`).toEqual([]);

    // working-tree leg: no line of any file under frontend/src (tracked or untracked, not ignored)
    // introduces an orange-red literal. The mock app's own <style> palette is governed by the
    // mock-freeze guards, so it is outside this console-scope scan.
    const litHits = orangeRedLiterals(worktreeLines());
    expect(litHits, `brand-orange-red literals in the working tree: [${litHits.join(", ")}]`).toEqual([]);
  });

  test("(fixture) the literal scan is live", () => {
    expect(orangeRedLiterals([{ file: "x.css", line: "color: #e8590c" }]).length).toBe(1);
    expect(orangeRedLiterals([{ file: "x.css", line: "color: #0d9488" }])).toEqual([]);
  });

  test("(c) every --state-err usage sits on a failure/error selector", () => {
    // characterization at base: every current usage (error-banner, rail-err, badge-err,
    // error-state, param-check.mismatch, li.invalid) matches the failure vocabulary; the guard
    // must hold as the redesign adds selectors. Fixture-negative proof below keeps it live.
    const failures = failureSelectorAudit();
    expect(failures, `--state-err used on non-failure UI:\n${failures.join("\n")}`).toEqual([]);
  });

  test("(fixture) the band + coral-exclusive logic refuses out-of-band and off-family values", () => {
    // characterization: exercises this file's own band math, not product code.
    expect(bandFor(25, 0.13)).toBe("err"); // coral mid-band
    expect(bandFor(210, 0.1)).toBe("info");
    expect(bandFor(350, 0.1)).toBe("err(wrap)"); // pure red sits OUTSIDE the reserved [10,70) band
    expect(bandFor(180, 0.001)).toBe("achromatic");
    // a mid-chroma value at hue 95 is warn, not err, even though it is orange-ish
    expect(bandFor(95, 0.12)).toBe("warn");
    // the local hex parser agrees with the stats path: graphite err #f0716b is coral-band
    const coral = colorStats(hexOrRgbTo255("#f0716b")!);
    expect(bandFor(coral.H, coral.C)).toBe("err");
    // and 3-digit hex + rgb() forms parse into the same space
    expect(hexOrRgbTo255("#fff")).toEqual([255, 255, 255]);
    expect(hexOrRgbTo255("rgb(0 128 0)")).toEqual([0, 128, 0]);
  });

  test("(fixture) the failure-selector audit is proven live (a planted usage fails)", () => {
    // characterization: proves (c) has teeth without touching product files — the audit function
    // runs against a synthetic in-memory source set.
    const planted = auditText("x { color: var(--state-err); } /* the friendly info pill */", "planted.css");
    expect(planted.length, "planted --state-err on a non-failure rule must be caught").toBe(1);
    const legit = auditText(".error-banner { border-color: var(--state-err); }", "legit.css");
    expect(legit).toEqual([]);
  });
});

describe("[TC-2.6] paper-only theme: zero dark-mode machinery", () => {
  test("no prefers-color-scheme, data-theme or dark selectors in served CSS or source", () => {
    // characterization (green at base by construction): Decision 1 makes the paper ground the
    // ONLY theme; this is the non-regression guard — a toggle added by any later slice fails here.
    const targets = [
      TOKENS,
      path.join(FRONTEND, "src", "app", "globals.css"),
      ...srcCssAndTs(),
      path.join(ROOT, "mock_app", "src", "mock_app", "ui", "templates", "base.html"),
    ];
    const hits: string[] = [];
    const PATTERN = /prefers-color-scheme|data-theme|\[dark\]|\.dark\s|\btheme-toggle\b/gi;
    for (const file of [...new Set(targets)]) {
      if (!fs.existsSync(file)) continue;
      const text = fs.readFileSync(file, "utf8");
      for (const m of text.matchAll(PATTERN)) {
        hits.push(`${path.relative(ROOT, file)}: ${m[0]}`);
      }
    }
    expect(hits, `theme machinery found: [${[...new Set(hits)].join(", ")}]`).toEqual([]);
  });
});

// ---------------------------------------------------------------- helpers

// Console scope only: the mock app is a separate synthetic target with its own warm palette in its
// <style> block (mistral S6, TC-7.x freeze guards), so its literals are governed there, not here.
/** Every line of every file under frontend/src that is tracked or untracked-and-not-ignored. Fail-closed:
 *  a git failure (non-zero status) or an empty/anchorless listing throws instead of scanning nothing. */
function worktreeLines(): { file: string; line: string }[] {
  const r = spawnSync("git", ["ls-files", "-co", "--exclude-standard", "-z", "--", "frontend/src"], {
    cwd: ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024,
  });
  expect(r.status, `git ls-files failed (status ${r.status}): ${r.stderr}`).toBe(0);
  const files = r.stdout.split("\0").filter((f) => f.length > 0);
  expect(files, "listing must contain the tokens.css anchor (an empty successful output cannot pass)").toContain(
    "frontend/src/styles/tokens.css",
  );
  const lines: { file: string; line: string }[] = [];
  for (const rel of files) {
    const abs = path.join(ROOT, rel);
    if (!fs.existsSync(abs) || !fs.statSync(abs).isFile()) continue; // listed but deleted in the worktree
    const buf = fs.readFileSync(abs);
    if (buf.includes(0)) continue; // binary
    for (const line of buf.toString("utf8").split("\n")) lines.push({ file: rel, line });
  }
  return lines;
}

/** Pure: orange-red [10,70) hex/rgb literals found in the given lines, as "file: literal". */
function orangeRedLiterals(lines: { file: string; line: string }[]): string[] {
  const hits: string[] = [];
  for (const { file, line } of lines) {
    for (const m of line.matchAll(/#[0-9a-fA-F]{3,8}\b|\brgba?\([^)]*\)/g)) {
      const rgb = hexOrRgbTo255(m[0]);
      if (!rgb) continue;
      const { C, H } = colorStats(rgb);
      if (C > CHROMATIC_FLOOR && H >= BANDS.err[0] && H < BANDS.err[1]) hits.push(`${file}: ${m[0]}`);
    }
  }
  return hits;
}

const FAILURE_VOCAB = /(err|error|fail|reject|invalid|mismatch|denied|danger)/i;
/** Strip custom-property references so the token NAME (--state-err) cannot satisfy the vocabulary
 *  check about the SELECTOR — the audit is about where the color lands, not what it is called. */
const scrub = (s: string): string => s.replace(/--[\w-]+/g, "");

function auditText(text: string, file: string): string[] {
  const bad: string[] = [];
  const lines = text.split("\n");
  for (let i = 0; i < lines.length; i++) {
    if (!lines[i]!.includes("var(--state-err")) continue;
    if (FAILURE_VOCAB.test(scrub(lines[i]!))) continue;
    // walk up to the enclosing rule header (CSS) or the JSX line's selector/class context (tsx)
    let header = "";
    for (let j = i; j >= 0 && j > i - 12; j--) {
      if (lines[j]!.includes("{")) {
        header = lines.slice(Math.max(0, j - 2), j + 1).join(" ");
        break;
      }
    }
    if (!FAILURE_VOCAB.test(scrub(header))) bad.push(`${file}:${i + 1}: ${lines[i]!.trim()}`);
  }
  return bad;
}

function failureSelectorAudit(): string[] {
  const bad: string[] = [];
  for (const file of srcCssAndTs()) {
    const text = fs.readFileSync(file, "utf8");
    if (!text.includes("var(--state-err")) continue;
    bad.push(...auditText(text, path.relative(ROOT, file)));
  }
  return bad;
}
