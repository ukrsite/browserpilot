// mistral-redesign Slice 6 — mock-app freeze guards ([TC-7.2], [TC-7.3], [TC-7.7]; QA §3.7).
// Pure unit/static gates, no stack. The mock app may be restyled ONLY inside base.html's single
// <style> block (lines 7-74 at base 726ed3f); everything else must stay byte-identical.
//
// TC tag note (D-8): the coverage script reads the tag from the vitest junit testcase NAME via
// `\[(TC-x.y)\]`. TC-7.2/7.3/7.7 appear bare in no other unit file; S6's consumed junit is filtered
// to THIS file only (`vitest run tests/unit/mock_freeze_guards.test.ts --reporter=junit ...`).
//
// Red discipline: tests asserting that the restyle EXISTS fail at base; carry-forward / structural
// guards are marked `// characterization:` and are legitimately green at base.
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

const ROOT = path.resolve(process.cwd(), "..");
const BASE = "726ed3f";
const TEMPLATES_REL = "mock_app/src/mock_app/ui/templates";
const BASE_HTML_REL = `${TEMPLATES_REL}/base.html`;
const STYLE_FIRST_LINE = 7; // `<style>` open tag at base
const STYLE_LAST_LINE = 74; // `</style>` close tag at base

function git(args: string[]): { status: number; stdout: string } {
  const r = spawnSync("git", args, { cwd: ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  return { status: r.status ?? -1, stdout: r.stdout ?? "" };
}
function baseBlob(rel: string): string {
  const r = git(["cat-file", "-p", `${BASE}:${rel}`]);
  expect(r.status, `git cat-file -p ${BASE}:${rel}`).toBe(0);
  return r.stdout;
}
function worktree(rel: string): string {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}

const STYLE_BLOCK_RE = /<style\b[^>]*>[\s\S]*?<\/style>/gi;
function styleBlocks(src: string): string[] {
  return src.match(STYLE_BLOCK_RE) ?? [];
}
function stripStyle(src: string): string {
  return src.replace(STYLE_BLOCK_RE, "");
}

/** Comparator under test: returns the first diverging offset of the style-stripped markup, or -1. */
function markupDivergence(baseline: string, current: string): number {
  const a = stripStyle(baseline);
  const b = stripStyle(current);
  if (a === b) return -1;
  const n = Math.min(a.length, b.length);
  for (let i = 0; i < n; i++) if (a[i] !== b[i]) return i;
  return n;
}

function baseTemplates(): string[] {
  const r = git(["ls-tree", "-r", "--name-only", BASE, "--", TEMPLATES_REL]);
  expect(r.status).toBe(0);
  return r.stdout.split("\n").filter(Boolean);
}

// ── [TC-7.2] style-stripped byte identity ─────────────────────────────────────────────────────

describe("[TC-7.2] style-stripped mock templates are byte-identical to the 726ed3f blobs", () => {
  test("[TC-7.2] baseline enumerates the 15 templates and base.html carries exactly one <style> block", () => {
    // characterization: structural precondition, true at base and must stay true.
    const names = baseTemplates();
    expect(names.length).toBe(15);
    expect(names).toContain(BASE_HTML_REL);
    expect(styleBlocks(baseBlob(BASE_HTML_REL)).length).toBe(1);
    expect(styleBlocks(worktree(BASE_HTML_REL)).length).toBe(1);
  });

  test("[TC-7.2] every template, style block stripped, is byte-identical to its baseline blob", () => {
    // characterization: green at base (nothing changed yet) and the guard that must stay green.
    for (const rel of baseTemplates()) {
      const idx = markupDivergence(baseBlob(rel), worktree(rel));
      expect(idx, `${rel}: markup outside the <style> block diverges from ${BASE} at offset ${idx}`).toBe(-1);
    }
  });

  test("[TC-7.2] no template was added or removed under the templates dir", () => {
    // characterization
    const now = fs
      .readdirSync(path.join(ROOT, TEMPLATES_REL))
      .map((f) => `${TEMPLATES_REL}/${f}`)
      .sort();
    expect(now).toEqual(baseTemplates().sort());
  });

  test("[TC-7.2] negative control: a planted DOM tweak outside the style block IS detected", () => {
    const baseline = baseBlob(BASE_HTML_REL);
    const wrapped = baseline.replace("<body>", "<body><div class=\"planted-wrapper\">").replace("</body>", "</div></body>");
    expect(wrapped).not.toBe(baseline);
    expect(markupDivergence(baseline, wrapped), "wrapper div outside <style> must diverge").toBeGreaterThanOrEqual(0);
    const textTweak = baseline.replace("Mock Business App</strong>", "Mock Business App!</strong>");
    expect(textTweak).not.toBe(baseline);
    expect(markupDivergence(baseline, textTweak), "text tweak in a non-style node must diverge").toBeGreaterThanOrEqual(0);
    const attrTweak = baseline.replace("<html lang=\"en\">", "<html lang=\"en\" data-x=\"1\">");
    expect(markupDivergence(baseline, attrTweak), "attribute tweak must diverge").toBeGreaterThanOrEqual(0);
    // and the comparator is not trigger-happy: an edit INSIDE the style block is invisible to it.
    const styleOnly = baseline.replace("--radius: 10px", "--radius: 999px");
    expect(styleOnly).not.toBe(baseline);
    expect(markupDivergence(baseline, styleOnly), "style-only edit must NOT diverge").toBe(-1);
  });

  test("[TC-7.2] the restyle exists: base.html's style block differs from the 726ed3f block", () => {
    const before = styleBlocks(baseBlob(BASE_HTML_REL))[0]!;
    const after = styleBlocks(worktree(BASE_HTML_REL))[0]!;
    expect(after, "base.html <style> block is still the graphite-era / cool-grey baseline").not.toBe(before);
  });

  test("[TC-7.2] the new ground is a warm paper: --bg is not the cool baseline #eef1f4 and is warm-hued and light", () => {
    const style = styleBlocks(worktree(BASE_HTML_REL))[0]!;
    const m = style.match(/--bg:\s*([^;]+);/);
    expect(m, "--bg declared in :root").not.toBeNull();
    const v = m![1]!.trim().toLowerCase();
    expect(v).not.toBe("#eef1f4");
    // hex warm-paper reading: R >= G >= B (warm), all channels light, not pure white.
    const hex = v.match(/^#([0-9a-f]{6})$/);
    if (hex) {
      const [r, g, b] = [0, 2, 4].map((i) => parseInt(hex[1]!.slice(i, i + 2), 16)) as [number, number, number];
      expect(Math.min(r, g, b), `--bg ${v} must be light`).toBeGreaterThanOrEqual(0xe8);
      expect(r >= g && g >= b && r > b, `--bg ${v} must be warm (R>=G>=B, R>B)`).toBe(true);
      expect(v).not.toBe("#ffffff");
    } else {
      const ok = v.match(/^oklch\(\s*([\d.]+)\s+([\d.]+)\s+([\d.]+)/);
      expect(ok, `--bg ${v} must be #rrggbb or oklch()`).not.toBeNull();
      expect(Number(ok![1])).toBeGreaterThanOrEqual(0.9);
      expect(Number(ok![3])).toBeGreaterThanOrEqual(50);
      expect(Number(ok![3])).toBeLessThanOrEqual(110);
    }
  });
});

// ── [TC-7.3] file-set + hunk-range gate ────────────────────────────────────────────────────────

/** Parse unified-0 hunk headers: returns old-side [start, end] and whether it is a pure insertion. */
function hunks(diff: string): { start: number; end: number; insertion: boolean }[] {
  const out: { start: number; end: number; insertion: boolean }[] = [];
  for (const m of diff.matchAll(/^@@ -(\d+)(?:,(\d+))? \+\d+(?:,\d+)? @@/gm)) {
    const a = Number(m[1]);
    const b = m[2] === undefined ? 1 : Number(m[2]);
    out.push(b === 0 ? { start: a, end: a, insertion: true } : { start: a, end: a + b - 1, insertion: false });
  }
  return out;
}
function isInsideStyleRange(h: { start: number; end: number; insertion: boolean }): boolean {
  // a pure insertion "after old line a" lands inside the block when STYLE_FIRST <= a < STYLE_LAST
  return h.insertion
    ? h.start >= STYLE_FIRST_LINE && h.start < STYLE_LAST_LINE
    : h.start >= STYLE_FIRST_LINE && h.end <= STYLE_LAST_LINE;
}

describe("[TC-7.3] mock-app diff is base.html's style block only", () => {
  test("[TC-7.3] hunk parser self-check: in-range, out-of-range and insertion hunks classify correctly", () => {
    const h = hunks("@@ -7,2 +7,3 @@\n@@ -80 +81 @@\n@@ -30,0 +31,4 @@\n@@ -74,0 +75 @@\n@@ -6 +6 @@\n");
    expect(h.map(isInsideStyleRange)).toEqual([true, false, true, false, false]);
  });

  test("[TC-7.3] `git diff 726ed3f --name-only -- mock_app/` is exactly [base.html] (no new files either)", () => {
    const tracked = git(["diff", BASE, "--name-only", "--", "mock_app/"]).stdout.split("\n").filter(Boolean);
    const untracked = git(["ls-files", "--others", "--exclude-standard", "--", "mock_app/"])
      .stdout.split("\n")
      .filter(Boolean);
    expect([...tracked, ...untracked].sort()).toEqual([BASE_HTML_REL]);
  });

  test("[TC-7.3] every base.html hunk lies inside lines 7-74 of the base, and at least one exists", () => {
    const diff = git(["diff", BASE, "-U0", "--", BASE_HTML_REL]).stdout;
    const hs = hunks(diff);
    expect(hs.length, "no restyle hunk found in base.html").toBeGreaterThan(0);
    for (const h of hs) {
      expect(isInsideStyleRange(h), `hunk old-lines ${h.start}-${h.end} lies outside <style> lines 7-74`).toBe(true);
    }
  });

  test("[TC-7.3] tests/mock_app/ has an empty diff against the base", () => {
    // characterization: the governance suite files stay byte-unchanged.
    expect(git(["diff", BASE, "--stat", "--", "tests/mock_app/"]).stdout.trim()).toBe("");
    expect(git(["ls-files", "--others", "--exclude-standard", "--", "tests/mock_app/"]).stdout.trim()).toBe("");
  });

  test("[TC-7.3] router, verify and testing modules under mock_app/ have an empty diff (no route/mount added)", () => {
    // characterization
    for (const scope of [
      "mock_app/src/mock_app/ui/app.py",
      "mock_app/src/mock_app/ui/challenges.py",
      "mock_app/src/mock_app/ui/customers.py",
      "mock_app/src/mock_app/ui/decoys.py",
      "mock_app/src/mock_app/ui/invoices.py",
      "mock_app/src/mock_app/ui/jobs.py",
      "mock_app/src/mock_app/verify/",
      "mock_app/src/mock_app/testing/",
      "mock_app/alembic/",
    ]) {
      expect(git(["diff", BASE, "--stat", "--", scope]).stdout.trim(), `${scope} must be unchanged`).toBe("");
    }
  });
});

// ── [TC-7.7] single-style-block static scan ────────────────────────────────────────────────────

function walk(dir: string, acc: string[] = []): string[] {
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    if (e.name === "__pycache__" || e.name === "node_modules" || e.name === ".venv") continue;
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walk(p, acc);
    else acc.push(p);
  }
  return acc;
}

describe("[TC-7.7] all mock-app CSS lives in base.html's single style block", () => {
  const baseHtmlAbs = path.join(ROOT, BASE_HTML_REL);
  const files = walk(path.join(ROOT, "mock_app")).filter((p) => /\.(html|jinja2?|j2|py|css)$/.test(p));

  test("[TC-7.7] zero <style> elements anywhere under mock_app/ outside base.html", () => {
    // characterization: carry-forward of the single-block rule.
    expect(files.length).toBeGreaterThan(15);
    const offenders = files.filter((p) => p !== baseHtmlAbs && /<style[\s>]/i.test(fs.readFileSync(p, "utf8")));
    expect(offenders.map((p) => path.relative(ROOT, p))).toEqual([]);
  });

  test("[TC-7.7] no standalone .css file exists under mock_app/", () => {
    // characterization
    expect(files.filter((p) => p.endsWith(".css")).map((p) => path.relative(ROOT, p))).toEqual([]);
  });

  test("[TC-7.7] zero <link rel=stylesheet> and zero @import/url() subresources in any mock template", () => {
    // characterization
    const tpls = walk(path.join(ROOT, TEMPLATES_REL));
    expect(tpls.length).toBe(15);
    for (const p of tpls) {
      const src = fs.readFileSync(p, "utf8");
      expect(/<link\b[^>]*rel\s*=\s*["']?stylesheet/i.test(src), `${path.basename(p)}: stylesheet link`).toBe(false);
      expect(/@import\b/i.test(src), `${path.basename(p)}: @import`).toBe(false);
      expect(/url\(\s*["']?(https?:)?\/\//i.test(src), `${path.basename(p)}: external url()`).toBe(false);
    }
  });

  test("[TC-7.7] base.html has exactly one style block and zero Jinja tags {{ }} / {% %} / {# #} inside it", () => {
    // characterization: Jinja closure inside CSS (TC-10.10 mvp).
    const blocks = styleBlocks(worktree(BASE_HTML_REL));
    expect(blocks.length).toBe(1);
    expect(/\{\{|\}\}|\{%|%\}|\{#|#\}/.test(blocks[0]!), "Jinja syntax inside the <style> block").toBe(false);
  });

  test("[TC-7.7] the restyled block introduces no unscoped hiding (display:none / visibility:hidden / opacity:0 only under a media or state scope)", () => {
    const block = styleBlocks(worktree(BASE_HTML_REL))[0]!;
    const css = block.replace(/\/\*[\s\S]*?\*\//g, "");
    expect(/(display\s*:\s*none|visibility\s*:\s*hidden|font-size\s*:\s*0\b|clip-path|position\s*:\s*absolute\s*;\s*left\s*:\s*-)/i.test(css),
      "hiding construct in the mock stylesheet (would flip worker visibility)").toBe(false);
  });
});
