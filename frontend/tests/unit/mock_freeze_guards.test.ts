// mistral-redesign Slice 6 — mock-app freeze guards ([TC-7.2], [TC-7.7]; QA §3.7), re-anchored by
// ci-first-green Slice 3. Pure unit/static gates, no stack. The mock app may be restyled ONLY inside
// base.html's single <style> block; everything else must stay byte-identical.
//
// Anchor: the committed manifest fixtures/mock_freeze_726ed3f.json (sha256 of every template with its
// <style> block stripped, as of base 726ed3f), produced by tests/tools/gen_mock_freeze_manifest.mjs from
// `git cat-file -p` of the base. The test itself runs no git and needs no history, so it works in a
// depth-1 CI clone. TC-7.3 (the base-diff audits of file set, hunk range and untouched modules) was
// retired by ci-first-green: it was a feature-scoped audit that cannot run without the base commit, the
// same precedent as 914a31e.
//
// TC tag note (D-8): the coverage script reads the tag from the vitest junit testcase NAME via
// `\[(TC-x.y)\]`. TC-7.2/7.7 appear bare in no other unit file; S6's consumed junit is filtered
// to THIS file only (`vitest run tests/unit/mock_freeze_guards.test.ts --reporter=junit ...`).
//
// Red discipline: tests asserting that the restyle EXISTS fail at base; carry-forward / structural
// guards are marked `// characterization:` and are legitimately green at base.
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

const ROOT = path.resolve(process.cwd(), "..");
const MANIFEST_FILE = "mock_freeze_726ed3f.json";
const TEMPLATES_REL = "mock_app/src/mock_app/ui/templates";
const BASE_HTML_REL = `${TEMPLATES_REL}/base.html`;

interface Manifest {
  base: string;
  generator: string;
  templatesDir: string;
  stripRegex: { source: string; flags: string };
  baseStyleBlocks: number;
  baseStyleBlockSha256: string;
  templates: { path: string; strippedSha256: string }[];
}

const manifest: Manifest = JSON.parse(
  fs.readFileSync(path.join(process.cwd(), "tests/unit/fixtures", MANIFEST_FILE), "utf8"),
) as Manifest;

function worktree(rel: string): string {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}
function sha256(s: string): string {
  return createHash("sha256").update(s, "utf8").digest("hex");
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

/** Pure freeze check: `listing` = templates dir listing (repo-relative paths), `read` = content reader. */
function freezeViolations(m: Manifest, listing: string[], read: (rel: string) => string): string[] {
  const out: string[] = [];
  const want = new Set(m.templates.map((t) => t.path));
  for (const rel of listing) if (!want.has(rel)) out.push(`extra template: ${rel}`);
  for (const t of m.templates) {
    if (!listing.includes(t.path)) {
      out.push(`missing template: ${t.path}`);
      continue;
    }
    if (sha256(stripStyle(read(t.path))) !== t.strippedSha256) out.push(`diverges from manifest: ${t.path}`);
  }
  return out;
}
function templatesListing(): string[] {
  return fs
    .readdirSync(path.join(ROOT, TEMPLATES_REL))
    .map((f) => `${TEMPLATES_REL}/${f}`)
    .sort();
}

// ── [TC-7.2] style-stripped byte identity ─────────────────────────────────────────────────────

describe("[TC-7.2] style-stripped mock templates are byte-identical to the 726ed3f blobs", () => {
  test("[TC-7.2] baseline enumerates the 15 templates and base.html carries exactly one <style> block", () => {
    // characterization: structural precondition, true at base and must stay true.
    const names = manifest.templates.map((t) => t.path);
    expect(names.length).toBe(15);
    expect(names).toContain(BASE_HTML_REL);
    expect(manifest.baseStyleBlocks).toBe(1);
    expect(styleBlocks(worktree(BASE_HTML_REL)).length).toBe(1);
  });

  test("[TC-7.2] every template, style block stripped, is byte-identical to its baseline blob", () => {
    // characterization: green at base (nothing changed yet) and the guard that must stay green.
    for (const t of manifest.templates) {
      expect(sha256(stripStyle(worktree(t.path))), `${t.path}: markup outside the <style> block diverges from the manifest`).toBe(
        t.strippedSha256,
      );
    }
  });

  test("[TC-7.2] no template was added or removed under the templates dir", () => {
    // characterization
    expect(templatesListing()).toEqual(manifest.templates.map((t) => t.path).sort());
  });

  test("[TC-7.2] negative control: a planted DOM tweak outside the style block IS detected", () => {
    const baseline = worktree(BASE_HTML_REL);
    // the worktree base.html stands in for the baseline; byte-identity to the manifest is asserted by the test above.
    const wrapped = baseline.replace("<body>", "<body><div class=\"planted-wrapper\">").replace("</body>", "</div></body>");
    expect(wrapped).not.toBe(baseline);
    expect(markupDivergence(baseline, wrapped), "wrapper div outside <style> must diverge").toBeGreaterThanOrEqual(0);
    const textTweak = baseline.replace("Mock Business App</strong>", "Mock Business App!</strong>");
    expect(textTweak).not.toBe(baseline);
    expect(markupDivergence(baseline, textTweak), "text tweak in a non-style node must diverge").toBeGreaterThanOrEqual(0);
    const attrTweak = baseline.replace("<html lang=\"en\">", "<html lang=\"en\" data-x=\"1\">");
    expect(markupDivergence(baseline, attrTweak), "attribute tweak must diverge").toBeGreaterThanOrEqual(0);
    // and the comparator is not trigger-happy: an edit INSIDE the style block is invisible to it.
    const styleOnly = baseline.replace(/--radius:\s*[^;]+;/, "--radius: 999px;");
    expect(styleOnly).not.toBe(baseline);
    expect(markupDivergence(baseline, styleOnly), "style-only edit must NOT diverge").toBe(-1);
  });

  test("[TC-7.2] the manifest strip regex is the one this test strips with", () => {
    expect(STYLE_BLOCK_RE.source).toBe(manifest.stripRegex.source);
    expect(STYLE_BLOCK_RE.flags).toBe(manifest.stripRegex.flags);
  });

  test("[TC-7.2] freezeViolations reports a mutated sha, a missing template and an extra template", () => {
    // hermetic: synthetic templates, so this test never depends on the worktree state.
    const files: Record<string, string> = {
      "t/a.html": "<p>a</p><style>x{}</style>",
      "t/b.html": "<p>b</p>",
    };
    const read = (rel: string) => files[rel]!;
    const m: Manifest = {
      ...manifest,
      templates: Object.keys(files).map((p) => ({ path: p, strippedSha256: sha256(stripStyle(files[p]!)) })),
    };
    const listing = Object.keys(files);
    expect(freezeViolations(m, listing, read)).toEqual([]);
    expect(freezeViolations(m, listing, (rel) => (rel === "t/b.html" ? "<p>B</p>" : files[rel]!))).toEqual(["diverges from manifest: t/b.html"]);
    expect(freezeViolations(m, ["t/b.html"], read)).toEqual(["missing template: t/a.html"]);
    expect(freezeViolations(m, [...listing, "t/c.html"], read)).toEqual(["extra template: t/c.html"]);
  });

  test("[TC-7.2] the restyle exists: base.html's style block differs from the 726ed3f block", () => {
    const after = styleBlocks(worktree(BASE_HTML_REL))[0]!;
    expect(sha256(after), "base.html <style> block is still the graphite-era / cool-grey baseline").not.toBe(
      manifest.baseStyleBlockSha256,
    );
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
