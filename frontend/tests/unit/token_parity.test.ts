// [TC-12.5] / [TC-12.7] — token governance, mechanically enforced (QA §3.12, UC-12-E1 / EC1).
// (a) design.md ↔ tokens.css bidirectional parity; (b) every var(--x) in frontend/src resolves
// to a tokens.css definition; (c) no raw color literals outside tokens.css; and single-token-
// source hygiene: exactly one tokens.css, imported first by globals.css, no parallel CSS
// pipeline, no non-relative @imports. Gate failure, not a review note (FR-82, AC-38).
import fs from "node:fs";
import path from "node:path";
import { describe, expect, test } from "vitest";

// vitest runs with the frontend package as cwd (`npm --prefix frontend run test`)
const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(process.cwd(), ".."); // repo root (design.md lives under .claude/rules/)
const TOKENS_CSS = path.join(FRONTEND, "src", "styles", "tokens.css");
const DESIGN_MD = path.join(ROOT, ".claude", "rules", "design.md");

const HEX = /#[0-9a-fA-F]{3,8}(?![0-9a-zA-Z-])/g;
const RGB = /\brgba?\(/g;
const HSL = /\bhsla?\(/g;

/** Recursively list files under `dir` whose basename passes `keep`, skipping `skip` dirs. */
function walk(dir: string, keep: (name: string) => boolean, skip: string[] = []): string[] {
  const out: string[] = [];
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    if (entry.isDirectory()) {
      if (skip.includes(entry.name)) continue;
      out.push(...walk(path.join(dir, entry.name), keep, skip));
    } else if (keep(entry.name)) {
      out.push(path.join(dir, entry.name));
    }
  }
  return out;
}

const isSourceFile = (name: string) => /\.(css|ts|tsx)$/.test(name) && !name.endsWith(".d.ts");

/** Every frontend/src/** stylesheet/TS source file (the product surface the guards apply to). */
function sourceFiles(): { file: string; text: string }[] {
  return walk(path.join(FRONTEND, "src"), isSourceFile).map((file) => ({
    file,
    text: fs.readFileSync(file, "utf8"),
  }));
}

/** Token names DEFINED in tokens.css (a `--x:` declaration). */
function definedTokens(): Set<string> {
  const text = fs.readFileSync(TOKENS_CSS, "utf8");
  return new Set([...text.matchAll(/(--[\w-]+)(?=\s*:)/g)].map((m) => m[1]!));
}

/** Token names CITED anywhere in .claude/rules/design.md. */
function citedTokens(): Set<string> {
  const text = fs.readFileSync(DESIGN_MD, "utf8");
  return new Set([...text.matchAll(/--[\w-]+/g)].map((m) => m[0]));
}

describe("[TC-12.5] token governance parity", () => {
  test("(a) design.md and tokens.css cite exactly the same token set (bidirectional)", () => {
    const defined = definedTokens();
    const cited = citedTokens();
    const definedNotCited = [...defined].filter((t) => !cited.has(t)).sort();
    const citedNotDefined = [...cited].filter((t) => !defined.has(t)).sort();
    expect(
      { definedNotCited, citedNotDefined },
      `design.md ↔ tokens.css parity broken — defined-but-not-cited: [${definedNotCited.join(", ")}]; cited-but-not-defined: [${citedNotDefined.join(", ")}]`,
    ).toEqual({ definedNotCited: [], citedNotDefined: [] });
  });

  test("(b) every var(--x) reference in frontend/src resolves to a tokens.css definition", () => {
    const defined = definedTokens();
    const orphans: string[] = [];
    for (const { file, text } of sourceFiles()) {
      for (const m of text.matchAll(/var\((--[\w-]+)\)/g)) {
        if (!defined.has(m[1]!)) orphans.push(`${path.relative(FRONTEND, file)}: var(${m[1]})`);
      }
    }
    expect(orphans, `unresolved var() references: [${orphans.join(", ")}]`).toEqual([]);
  });

  test("(c) no raw color literals in frontend/src outside tokens.css", () => {
    const hits: string[] = [];
    for (const { file, text } of sourceFiles()) {
      if (path.resolve(file) === path.resolve(TOKENS_CSS)) continue; // the one sanctioned source
      for (const re of [HEX, RGB, HSL]) {
        for (const m of text.matchAll(re)) {
          hits.push(`${path.relative(FRONTEND, file)}: ${m[0]}`);
        }
      }
    }
    expect(hits, `raw colors outside tokens.css: [${hits.join(", ")}]`).toEqual([]);
  });
});

describe("[TC-12.7] single token source", () => {
  test("one tokens.css, imported first, no parallel CSS pipeline, relative @imports only", () => {
    // Exactly one file named tokens.css under frontend/ (excluding node_modules/.next).
    const tokenFiles = walk(FRONTEND, (n) => n === "tokens.css", ["node_modules", ".next"]);
    expect(
      tokenFiles.map((f) => path.relative(FRONTEND, f)).sort(),
      `expected exactly one tokens.css, found: [${tokenFiles.map((f) => path.relative(FRONTEND, f)).join(", ")}]`,
    ).toEqual([path.join("src", "styles", "tokens.css")]);

    // globals.css's first non-comment code line is the tokens import.
    const globals = fs
      .readFileSync(path.join(FRONTEND, "src", "app", "globals.css"), "utf8")
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l.length > 0 && !l.startsWith("/*") && !l.startsWith("*"));
    expect(globals[0]).toBe('@import "../styles/tokens.css";');

    // No CSS-pipeline config or dialect files anywhere in frontend/ (node_modules/.next excluded);
    // styled-components is likewise absent from the dependency manifest.
    const pipeline = walk(
      FRONTEND,
      (n) =>
        /^tailwind\.config\./.test(n) ||
        /^postcss\.config\./.test(n) ||
        /^\.postcssrc/.test(n) ||
        /\.(scss|sass)$/.test(n) ||
        /^svelte\.config\./.test(n),
      ["node_modules", ".next"],
    );
    expect(pipeline.map((f) => path.relative(FRONTEND, f)), `CSS pipeline configs: [${pipeline.join(", ")}]`).toEqual([]);
    const pkg = JSON.parse(fs.readFileSync(path.join(FRONTEND, "package.json"), "utf8"));
    const deps = { ...(pkg.dependencies ?? {}), ...(pkg.devDependencies ?? {}) };
    expect(Object.keys(deps)).not.toContain("styled-components");

    // Every @import in frontend/src/**/*.css is a repo-relative path (no http/url imports).
    const badImports: string[] = [];
    for (const css of walk(path.join(FRONTEND, "src"), (n) => n.endsWith(".css"))) {
      for (const m of fs.readFileSync(css, "utf8").matchAll(/@import\s+(?:url\(\s*)?["']([^"']+)["']/g)) {
        if (!m[1]!.startsWith(".")) {
          badImports.push(`${path.relative(FRONTEND, css)}: @import ${m[1]}`);
        }
      }
    }
    expect(badImports, `non-relative @imports: [${badImports.join(", ")}]`).toEqual([]);
  });
});

// [TC-10.3] — mistral-redesign S1: the token registry grows to the new identity set. QA row TC-10.3
// names the additions; the [TC-12.5]/[TC-12.7] governance above is kept UNMODIFIED (titles and
// bodies) — this slice only extends the registry the parity gate governs.
describe("[TC-10.3] mistral token registry: new names defined, old names kept", () => {
  // New mistral-era tokens (design Decisions 1-3): violet family, proposed aliases, faint ink,
  // and the type-scale tokens the redesign declares. Every one MUST be defined in tokens.css.
  const MISTRAL_ADDITIONS = [
    "--state-violet",
    "--state-violet-on",
    "--state-violet-tint",
    "--state-proposed",
    "--state-proposed-on",
    "--state-proposed-tint",
    "--on-surface-faint",
    "--text-title",
    "--text-heading",
    "--text-body",
    "--tracking-title",
  ] as const;

  test("every mistral-era token name is defined in tokens.css", () => {
    // RED at base: none of these exist in the graphite registry.
    const defined = definedTokens();
    const missing = MISTRAL_ADDITIONS.filter((t) => !defined.has(t));
    expect(missing, `mistral tokens missing from tokens.css: [${missing.join(", ")}]`).toEqual([]);
  });

  test("--state-proposed aliases --state-violet by var reference, not a parallel value", () => {
    // RED at base: --state-proposed is not declared at all.
    const text = fs.readFileSync(TOKENS_CSS, "utf8");
    for (const suffix of ["", "-on", "-tint"] as const) {
      const name = `--state-proposed${suffix}`;
      const source = new RegExp(`--state-proposed${suffix}\\s*:\\s*var\\(\\s*--state-violet${suffix}\\s*\\)`);
      expect(text, `${name} must be declared as var(--state-violet${suffix})`).toMatch(source);
    }
  });

  test("the graphite-era names stay defined (additive-only registry growth)", () => {
    // characterization: the redesign replaces VALUES but must not orphan existing consumers —
    // every pre-redesign token stays declared (green at base, must stay green).
    const defined = definedTokens();
    const legacy = [
      "--bg", "--surface", "--surface-raised", "--surface-sunken",
      "--on-surface", "--on-surface-muted", "--border", "--accent", "--on-accent",
      "--state-ok", "--state-ok-on", "--state-ok-tint",
      "--state-warn", "--state-warn-on", "--state-warn-tint",
      "--state-err", "--state-err-on", "--state-err-tint",
      "--state-info", "--state-info-on", "--state-info-tint",
      "--state-neutral", "--state-neutral-on", "--state-neutral-tint",
      "--font-sans", "--font-mono",
      "--duration-fast", "--duration-base", "--duration-slow", "--ease-out", "--ease-in-out",
      "--rail",
      "--space-1", "--space-2", "--space-3", "--space-4", "--space-5", "--space-6", "--space-7", "--space-8",
      "--lh-tight", "--lh-snug", "--lh-base", "--lh-loose",
      "--section-gap-sm", "--section-gap-md", "--section-gap-lg",
      "--elev-1", "--elev-2",
    ];
    const dropped = legacy.filter((t) => !defined.has(t));
    expect(dropped, `tokens.css dropped pre-redesign names (breaks consumers): [${dropped.join(", ")}]`).toEqual([]);
  });
});
