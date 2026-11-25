// mistral-redesign Slice 7 — [TC-10.4] view-transition guard (QA §3.10; security pre-review constraints
// 1-8 of the S7 slice). Pure unit/static gate: no stack.
//
// TC tag note (D-8 phantom-pass rule): diff_guards.test.ts:88 carries a bare ui-modernization
// `[TC-10.4]` describe. The coverage script (scripts/check_tc_coverage.py) reads the tag from the
// vitest junit testcase NAME via TAG_RE `\[(TC-x.y)\]` — a `#suffix` would NOT collapse to TC-10.4 —
// so the carrier here uses the plain `[TC-10.4]` tag, with a distinguishing "(mistral S7 ...)" title
// tail, and S7's consumed junit is filtered to THIS file only
// (`vitest run tests/unit/vt_guard.test.ts --reporter=junit --outputFile=../reports/junit-s7-vitest.xml`).
// The full-suite report is never a coverage input.
//
// Wrapper contract these tests are written against (frontend/src/app/ViewTransition.tsx must export):
//   - `ViewTransition`            : client component mounted by layout.tsx around the shell tree
//   - `runViewTransition(update)` : calls `update` EXACTLY once; wraps it in
//                                   document.startViewTransition when available; when the API is
//                                   missing or throws, calls update plainly; never throws, never
//                                   leaves a rejected promise unhandled
//   - `shouldInterceptClick(event, anchor)` : true only for a same-origin, primary-button,
//                                   unmodified click on an <a> with no target/download, whose
//                                   destination is not /logout, /login, /api/* or hash-only
// Until the module exists every wrapper test fails RED at the dynamic import (the red state).
import { ESLint } from "eslint";
import { spawnSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import { afterEach, describe, expect, test } from "vitest";

const FRONTEND = path.resolve(process.cwd());
const ROOT = path.resolve(FRONTEND, "..");
const BASE = "726ed3f";
const WRAPPER_REL = "frontend/src/app/ViewTransition.tsx";
const WRAPPER_ABS = path.join(ROOT, WRAPPER_REL);

function git(args: string[]): { status: number; stdout: string } {
  const r = spawnSync("git", args, { cwd: ROOT, encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  return { status: r.status ?? -1, stdout: r.stdout ?? "" };
}
function read(rel: string): string {
  return fs.readFileSync(path.join(ROOT, rel), "utf8");
}
/** Strip block and whole-line/trailing `//` comments so prose never trips a code scan. */
function stripComments(src: string): string {
  return src.replace(/\/\*[\s\S]*?\*\//g, "").replace(/(^|[\s;{}])\/\/.*$/gm, "$1");
}

/** Files S7 owns/changes, plus anything new or modified in the working tree under frontend/src. */
function scannedSources(): string[] {
  const fixed = [WRAPPER_REL, "frontend/src/app/layout.tsx"];
  const dirty = git(["status", "--porcelain", "--untracked-files=all", "--", "frontend/src"])
    .stdout.split("\n")
    .filter(Boolean)
    .map((l) => l.slice(3).trim())
    .filter((p) => /\.(tsx?|css)$/.test(p) && !p.includes("/.claude/") && fs.existsSync(path.join(ROOT, p)));
  return [...new Set([...fixed, ...dirty])].filter((p) => !p.endsWith(".css"));
}

// ── (1) + (6) static source constraints ───────────────────────────────────────────────────────

const FORBIDDEN: [string, RegExp][] = [
  ["JSX/inline style attribute", /\bstyle\s*=/],
  ["element .style access", /\.style\b/],
  ["setProperty", /\bsetProperty\s*\(/],
  ["setAttribute('style')", /setAttribute\(\s*['"`]style['"`]/],
  ["inline <style> element", /<style[\s>]/],
  ["dangerouslySetInnerHTML", /dangerouslySetInnerHTML/],
  ["NEXT_PUBLIC_* other than the API origin (C12)", /NEXT_PUBLIC_(?!API_ORIGIN\b)/],
];
const WRAPPER_ONLY_FORBIDDEN: [string, RegExp][] = [
  ["cookie access", /\bdocument\.cookie\b/],
  ["localStorage/sessionStorage", /\b(local|session)Storage\b/],
  ["session/csrf reads", /\b(fetchSession|useSession|csrf)\w*/i],
  ["console logging", /\bconsole\s*\./],
  ["window.location mutation", /\blocation\s*\.\s*(href|assign|replace|pathname)\s*(=[^=]|\()/],
  ["network calls", /\b(fetch|XMLHttpRequest|sendBeacon)\b/],
];

describe("[TC-10.4] (mistral S7 view-transition guard) static source constraints", () => {
  test("ViewTransition.tsx exists as a client component", () => {
    expect(fs.existsSync(WRAPPER_ABS), `${WRAPPER_REL} must exist`).toBe(true);
    expect(stripComments(read(WRAPPER_REL))).toMatch(/^\s*["']use client["']/);
  });

  test("no inline style / setProperty / <style> / dangerouslySetInnerHTML / stray NEXT_PUBLIC_ in new or changed source", () => {
    expect(fs.existsSync(WRAPPER_ABS), "wrapper must exist to be scanned").toBe(true);
    const hits: string[] = [];
    for (const rel of scannedSources()) {
      const code = stripComments(read(rel));
      for (const [label, re] of FORBIDDEN) if (re.test(code)) hits.push(`${rel}: ${label}`);
    }
    expect(hits).toEqual([]);
  });

  test("the wrapper reads no cookies/storage/session, logs nothing, makes no network call, mutates no location", () => {
    expect(fs.existsSync(WRAPPER_ABS), "wrapper must exist to be scanned").toBe(true);
    const code = stripComments(read(WRAPPER_REL));
    const hits = WRAPPER_ONLY_FORBIDDEN.filter(([, re]) => re.test(code)).map(([l]) => l);
    expect(hits).toEqual([]);
  });

  test("the scanner is live: a seeded violation of each pattern is detected", () => {
    // characterization (negative control)
    const seeded = [
      '<div style={{ color: "red" }} />',
      "el.style.viewTransitionName = 'x'",
      "el.style.setProperty('view-transition-name', 'x')",
      "el.setAttribute('style', 'x')",
      "<style>a{}</style>",
      "<div dangerouslySetInnerHTML={{ __html: x }} />",
      "process.env.NEXT_PUBLIC_SECRET",
    ];
    for (const s of seeded) expect(FORBIDDEN.some(([, re]) => re.test(stripComments(s))), s).toBe(true);
  });

  test("eslint (style-attribute ban, react/no-danger, C12) reports zero errors on the wrapper and layout", async () => {
    expect(fs.existsSync(WRAPPER_ABS), "wrapper must exist to be linted").toBe(true);
    const eslint = new ESLint({ cwd: FRONTEND });
    const results = await eslint.lintFiles(["src/app/ViewTransition.tsx", "src/app/layout.tsx"]);
    const msgs = results.flatMap((r) => r.messages.filter((m) => m.severity === 2).map((m) => `${r.filePath}: ${m.ruleId}: ${m.message}`));
    expect(msgs).toEqual([]);
  });

  test("the existing eslint style/danger guards and fixtures are unmodified (still proven live)", () => {
    // characterization
    const files = [
      "frontend/tests/unit/eslint_style_guard.test.ts",
      "frontend/tests/unit/eslint_guard.test.ts",
      "frontend/tests/unit/fixtures/StyleFixture.tsx",
      "frontend/tests/unit/fixtures/DangerousFixture.tsx",
      "frontend/eslint.config.mjs",
    ];
    for (const f of files) expect(git(["diff", "HEAD", "--exit-code", "--", f]).status, `${f} must show zero diff vs HEAD`).toBe(0);
  });
});

// ── layout.tsx contract (3) ───────────────────────────────────────────────────────────────────

describe("[TC-10.4] (mistral S7 view-transition guard) layout.tsx contract", () => {
  const layout = (): string => stripComments(read("frontend/src/app/layout.tsx"));

  test("layout mounts the ViewTransition wrapper", () => {
    expect(layout()).toMatch(/import\s+\{[^}]*\bViewTransition\b[^}]*\}\s+from\s+["'](\.\/ViewTransition|@\/app\/ViewTransition)["']/);
    expect(layout()).toMatch(/<ViewTransition\b/);
  });

  test("layout keeps dynamic = force-dynamic and the main#main-then-Nav DOM order (TC-23.1 / TC-1.4)", () => {
    // characterization (carry-forward the wrapper must not disturb)
    const src = layout();
    expect(src).toMatch(/export const dynamic\s*=\s*["']force-dynamic["']/);
    const main = src.indexOf('<main id="main">');
    const nav = src.indexOf("<Nav />");
    expect(main, "<main id=\"main\"> present").toBeGreaterThan(-1);
    expect(nav, "<Nav /> present").toBeGreaterThan(-1);
    expect(main, "main precedes Nav in source order").toBeLessThan(nav);
    expect(src).toMatch(/<div className="shell">/);
    expect(src).toMatch(/<SessionProvider>/);
  });
});

// ── (8) + (7) stylesheet constraints ──────────────────────────────────────────────────────────

describe("[TC-10.4] (mistral S7 view-transition guard) globals.css view-transition section", () => {
  const css = (): string => read("frontend/src/app/globals.css");
  const stripped = (): string => css().replace(/\/\*[\s\S]*?\*\//g, "");

  function rules(src: string): { sel: string; body: string; reduced: boolean }[] {
    const out: { sel: string; body: string; reduced: boolean }[] = [];
    const mediaRe = /@media\s*([^{]*)\{((?:[^{}]*\{[^{}]*\})*[^{}]*)\}/g;
    const plain = src.replace(mediaRe, (_m, cond: string, inner: string) => {
      for (const r of inner.matchAll(/([^{}]+)\{([^{}]*)\}/g)) {
        out.push({ sel: r[1]!.trim(), body: r[2]!, reduced: /prefers-reduced-motion\s*:\s*reduce/.test(cond) });
      }
      return "";
    });
    for (const r of plain.matchAll(/([^{}]+)\{([^{}]*)\}/g)) out.push({ sel: r[1]!.trim(), body: r[2]!, reduced: false });
    return out;
  }
  const vt = (): { sel: string; body: string; reduced: boolean }[] => rules(stripped()).filter((r) => /::view-transition/.test(r.sel));

  test("::view-transition-old(root) and ::view-transition-new(root) animation rules exist", () => {
    const sels = vt()
      .filter((r) => !r.reduced)
      .map((r) => r.sel)
      .join(",");
    expect(sels).toMatch(/::view-transition-old\(root\)/);
    expect(sels).toMatch(/::view-transition-new\(root\)/);
  });

  test("fade durations are token-bound (var(--duration-fast|base|slow)) with no literal time", () => {
    const animated = vt().filter((r) => !r.reduced && /animation/.test(r.body));
    expect(animated.length).toBeGreaterThanOrEqual(1);
    for (const r of animated) {
      expect(r.body, `${r.sel}: must use a --duration-* token`).toMatch(/var\(--duration-(fast|base|slow)\)/);
      expect(r.body.replace(/var\([^)]*\)/g, ""), `${r.sel}: no literal duration`).not.toMatch(/\b\d*\.?\d+m?s\b/);
    }
  });

  test("a prefers-reduced-motion: reduce block sets animation none on ::view-transition-*", () => {
    const reduced = vt().filter((r) => r.reduced);
    expect(reduced.length).toBeGreaterThanOrEqual(1);
    expect(reduced.some((r) => /animation\s*:\s*none/.test(r.body))).toBe(true);
  });

  test("view-transition-name hooks come from class selectors only", () => {
    const named = rules(stripped()).filter((r) => /view-transition-name\s*:/.test(r.body));
    for (const r of named) expect(r.sel, `view-transition-name must hang off a class selector, got "${r.sel}"`).toMatch(/\.[A-Za-z_-]/);
    // and no element-level / universal naming that would spawn a second competing transition group
    for (const r of named) expect(r.sel.trim()).not.toMatch(/^(\*|html|body|main|header|nav)\s*$/);
  });

  test("no cross-origin @import / url() / font in the stylesheet (constraint 8)", () => {
    // characterization (the stylesheet is local-only at the base; S7's append must keep it so)
    const src = stripped();
    expect(src).not.toMatch(/@import\s+(url\(\s*)?["']?(https?:)?\/\//i);
    expect(src).not.toMatch(/url\(\s*["']?(https?:)?\/\//i);
    expect(src).not.toMatch(/@font-face/i);
    for (const m of src.matchAll(/@import\s+(?:url\()?["']?([^"')\s;]+)/g)) expect(m[1]!, "only local @import allowed").toMatch(/^\.\.?\//);
  });
});

// ── zero-diff constraint (2) + frozen files (5) ───────────────────────────────────────────────

describe("[TC-10.4] (mistral S7 view-transition guard) frozen files", () => {
  test.each(["frontend/src/middleware.ts", "frontend/next.config.ts", "frontend/package.json", "frontend/src/components/SessionProvider.tsx"])(
    "%s has zero diff vs the mistral base",
    (f) => {
      // characterization: S7 must not touch wiring, dependencies, or the router.replace/session logic
      const r = git(["diff", BASE, "--exit-code", "--", f]);
      expect(r.status, `${f} must be byte-identical to ${BASE}`).toBe(0);
    },
  );
});

// ── wrapper runtime behavior (4) + (5): jsdom ─────────────────────────────────────────────────

type VtMod = {
  runViewTransition: (update: () => void) => void;
  shouldInterceptClick: (event: MouseEvent, anchor: HTMLAnchorElement | null) => boolean;
};
async function loadWrapper(): Promise<VtMod> {
  const mod = (await import(/* @vite-ignore */ WRAPPER_ABS)) as Partial<VtMod>;
  expect(typeof mod.runViewTransition, "ViewTransition.tsx must export runViewTransition").toBe("function");
  expect(typeof mod.shouldInterceptClick, "ViewTransition.tsx must export shouldInterceptClick").toBe("function");
  return mod as VtMod;
}

type DocWithVt = { startViewTransition?: unknown };
const doc = (): DocWithVt => document as unknown as DocWithVt;

describe("[TC-10.4] (mistral S7 view-transition guard) runViewTransition fallback", () => {
  afterEach(() => {
    delete doc().startViewTransition;
  });

  test("API missing: update runs exactly once, synchronously, without error", async () => {
    const { runViewTransition } = await loadWrapper();
    delete doc().startViewTransition;
    let n = 0;
    expect(() => runViewTransition(() => void n++)).not.toThrow();
    expect(n).toBe(1);
  });

  test("API throws: update still runs exactly once and nothing escapes", async () => {
    const { runViewTransition } = await loadWrapper();
    doc().startViewTransition = () => {
      throw new TypeError("boom");
    };
    let n = 0;
    expect(() => runViewTransition(() => void n++)).not.toThrow();
    expect(n).toBe(1);
  });

  test("API present: startViewTransition is called once with a callback that performs the update once", async () => {
    const { runViewTransition } = await loadWrapper();
    let calls = 0;
    let n = 0;
    doc().startViewTransition = (cb: () => void) => {
      calls++;
      cb();
      return { ready: Promise.resolve(), finished: Promise.resolve(), updateCallbackDone: Promise.resolve() };
    };
    runViewTransition(() => void n++);
    expect(calls).toBe(1);
    expect(n).toBe(1);
  });

  test("rejected ready/finished/updateCallbackDone promises never surface as unhandled rejections", async () => {
    const { runViewTransition } = await loadWrapper();
    const seen: unknown[] = [];
    const onUnhandled = (e: unknown): void => void seen.push(e);
    process.on("unhandledRejection", onUnhandled);
    try {
      doc().startViewTransition = (cb: () => void) => {
        cb();
        return {
          ready: Promise.reject(new Error("skipped")),
          finished: Promise.reject(new Error("skipped")),
          updateCallbackDone: Promise.reject(new Error("skipped")),
        };
      };
      expect(() => runViewTransition(() => undefined)).not.toThrow();
      await new Promise((r) => setTimeout(r, 50));
      expect(seen).toEqual([]);
    } finally {
      process.off("unhandledRejection", onUnhandled);
    }
  });
});

describe("[TC-10.4] (mistral S7 view-transition guard) shouldInterceptClick scope", () => {
  const anchor = (href: string, attrs: Record<string, string> = {}): HTMLAnchorElement => {
    const a = document.createElement("a");
    a.setAttribute("href", href);
    for (const [k, v] of Object.entries(attrs)) a.setAttribute(k, v);
    document.body.appendChild(a);
    return a;
  };
  // detail 1 = a real mouse click; keyboard-generated clicks carry detail 0 (see the keyboard test below)
  const click = (init: MouseEventInit = {}): MouseEvent => new MouseEvent("click", { button: 0, detail: 1, bubbles: true, cancelable: true, ...init });
  afterEach(() => {
    document.body.replaceChildren();
  });

  test("a plain same-origin primary click on a console link is intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    for (const href of ["/tasks", "/tasks/abc", "/tasks/abc/verification", "/approvals?x=1", "/audit", `${window.location.origin}/tasks`]) {
      expect(shouldInterceptClick(click(), anchor(href)), href).toBe(true);
    }
  });

  test("a keyboard-generated click (detail 0, Enter on a link) is never intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    expect(shouldInterceptClick(click({ detail: 0 }), anchor("/tasks"))).toBe(false);
  });

  test("modified or non-primary clicks are never intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    const a = anchor("/tasks");
    for (const init of [{ metaKey: true }, { ctrlKey: true }, { shiftKey: true }, { altKey: true }, { button: 1 }, { button: 2 }]) {
      expect(shouldInterceptClick(click(init), a), JSON.stringify(init)).toBe(false);
    }
  });

  test("target / download / cross-origin links are never intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    expect(shouldInterceptClick(click(), anchor("/tasks", { target: "_blank" }))).toBe(false);
    expect(shouldInterceptClick(click(), anchor("/tasks", { download: "" }))).toBe(false);
    expect(shouldInterceptClick(click(), anchor("https://evil.example/tasks"))).toBe(false);
    expect(shouldInterceptClick(click(), anchor("//evil.example/tasks"))).toBe(false);
    expect(shouldInterceptClick(click(), anchor("mailto:a@b.c"))).toBe(false);
  });

  test("/logout, /login, /api/* and hash-only links are never intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    for (const href of ["/logout", "/logout?x=1", "/login", "/login?reason=expired", "/api/auth/session", "/api/tasks", "#main", "#task-list", `${window.location.pathname}#top`]) {
      expect(shouldInterceptClick(click(), anchor(href)), href).toBe(false);
    }
  });

  test("a null anchor (click not on a link) is not intercepted", async () => {
    const { shouldInterceptClick } = await loadWrapper();
    expect(shouldInterceptClick(click(), null)).toBe(false);
  });
});
