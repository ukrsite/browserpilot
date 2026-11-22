// mistral-redesign Slice 9 (TC-11.2, FR-95, AC-46, Condition 7): the visual-evidence manifest is
// checked mechanically against the capture matrix before AC-46 can be claimed. This file is the
// mistral carrier; the ui-modernization check (evidence_manifest.test.ts) stays pointed at its own
// set and is asserted untouched below.
//
// Matrix per set: 8 console routes x {1280, 375} + 8 mock pages x {1280} = 24 PNGs, plus the motion
// artifacts under docs/design/mistral-redesign/motion/ (TC-11.3). The identity assertions read the
// committed computed-style baselines (the same capture run), so "graphite before / paper after" is a
// recorded browser fact, not a reviewer's impression.
import { existsSync, readFileSync } from "node:fs";
import path from "node:path";

import { describe, expect, it } from "vitest";

const REPO = path.resolve(process.cwd(), "..");
const DOCS = path.join(REPO, "docs", "design", "mistral-redesign");
const MANIFEST = path.join(DOCS, "manifest.json");

const CONSOLE_SLUGS = [
  "login",
  "tasks",
  "tasks_new",
  "task_detail",
  "task_verification",
  "approvals",
  "approval_detail",
  "audit",
];
const CONSOLE_WIDTHS = [1280, 375];
const MOCK_SLUGS = [
  "mock_login",
  "mock_dashboard",
  "mock_customers",
  "mock_customers_detail",
  "mock_jobs",
  "mock_jobs_detail",
  "mock_invoices",
  "mock_invoices_detail",
];

// Motion artifacts (TC-11.3 a-d). Frame count is the spec's fixed loop length.
const FADE_FRAMES = 8;
const MOTION_FILES = [
  ...Array.from({ length: FADE_FRAMES }, (_, i) => `motion/fade-frames/frame-${String(i).padStart(2, "0")}.png`),
  "motion/fade-frames.json",
  "motion/reduced-motion-approvals-1280.png",
  "motion/reduced-motion.json",
  "motion/instant-step-tasks-1280.png",
  "motion/instant-step.json",
  "motion/a5-degrade-approvals-1280.png",
  "motion/a5-degrade.json",
];

// The browser's computed body background for the two identities, as recorded by capture_evidence.
const GRAPHITE_BODY = "rgb(15, 17, 21)"; // ui-modernization console plane (before, base 726ed3f)
const PAPER_BODY = "oklch(0.982 0.005 85)"; // mistral paper ground as computed by Chromium (after, console)
const MOCK_BEFORE_BODY = "rgb(238, 241, 244)"; // pre-restyle mock ground (before, mock pages)
const MOCK_PAPER_BODY = "rgb(247, 242, 232)"; // warm mock ground after the base.html style-block restyle

function expectedSet(set: string): string[] {
  return [
    ...CONSOLE_SLUGS.flatMap((slug) => CONSOLE_WIDTHS.map((w) => `${set}/${slug}-${w}.png`)),
    ...MOCK_SLUGS.map((slug) => `${set}/${slug}-1280.png`),
  ];
}

interface Manifest {
  tc?: string;
  sets?: Record<string, string[]>;
  motion?: string[];
  matrix?: { captures_per_set?: number };
}

function loadManifest(): Manifest {
  expect(existsSync(MANIFEST), `missing ${path.relative(REPO, MANIFEST)} — run the S9 capture walk`).toBe(true);
  return JSON.parse(readFileSync(MANIFEST, "utf8")) as Manifest;
}

function bodyBackground(set: string, slug: string, width: number): string {
  const file = path.join(DOCS, "baselines", set, `${slug}-${width}.json`);
  expect(existsSync(file), `missing baseline ${path.relative(REPO, file)}`).toBe(true);
  const base = JSON.parse(readFileSync(file, "utf8")) as { styles?: { body?: { backgroundColor?: string } } };
  return base.styles?.body?.backgroundColor ?? "";
}

describe("mistral evidence manifest [TC-11.2]", () => {
  const manifest = loadManifest();

  it("lists exactly 24 PNG paths per set (48 before+after), no extras, no gaps", () => {
    const sets = manifest.sets ?? {};
    expect(Object.keys(sets).sort()).toEqual(["after", "before"]);
    expect(manifest.matrix?.captures_per_set).toBe(24);
    for (const set of ["before", "after"]) {
      const paths = sets[set] ?? [];
      expect(paths.length, `${set}: manifest length must be EXACTLY the matrix size (24)`).toBe(24);
      expect([...paths].sort(), `${set}: path set mismatch vs the capture matrix`).toEqual(
        [...expectedSet(set)].sort(),
      );
      expect(new Set(paths).size, `${set}: duplicate manifest entries`).toBe(paths.length);
    }
    const all = [...(sets.before ?? []), ...(sets.after ?? [])];
    expect(new Set(all).size, "48 paths must be pairwise distinct across sets").toBe(48);
  });

  it("every manifest PNG exists on disk at its deterministic name", () => {
    const sets = manifest.sets ?? {};
    const missing = Object.entries(sets)
      .flatMap(([set, paths]) => (paths ?? []).map((p) => [set, p] as const))
      .filter(([, p]) => !existsSync(path.join(DOCS, p)))
      .map(([set, p]) => `${set}: ${p}`);
    expect(missing, `missing captures (AC-46 unmet):\n${missing.join("\n")}`).toEqual([]);
  });

  it("the motion evidence (TC-11.3 a-d) is listed and present", () => {
    const listed = manifest.motion ?? [];
    expect([...listed].sort()).toEqual([...MOTION_FILES].sort());
    const missing = MOTION_FILES.filter((p) => !existsSync(path.join(DOCS, p)));
    expect(missing, `missing motion artifacts:\n${missing.join("\n")}`).toEqual([]);
  });

  it("the before set renders the graphite console identity and the after set the paper identity", () => {
    for (const slug of CONSOLE_SLUGS) {
      for (const w of CONSOLE_WIDTHS) {
        expect(bodyBackground("before", slug, w), `before/${slug}-${w} body background`).toBe(GRAPHITE_BODY);
        expect(bodyBackground("after", slug, w), `after/${slug}-${w} body background`).toBe(PAPER_BODY);
      }
    }
  });

  it("the mock set changes between before and after (frozen DOM, restyled style block only)", () => {
    // mock_login has a PNG but no computed-style baseline (capture_mock_login.mjs is PNG-only by design)
    for (const slug of MOCK_SLUGS.filter((s) => s !== "mock_login")) {
      const b = bodyBackground("before", slug, 1280);
      const a = bodyBackground("after", slug, 1280);
      expect(b, `before/${slug} body background (pre-restyle mock ground)`).toBe(MOCK_BEFORE_BODY);
      expect(a, `after/${slug} body background must be the warm mock paper ground`).toBe(MOCK_PAPER_BODY);
    }
  });
});

describe("ui-modernization evidence check untouched [TC-11.2]", () => {
  it("evidence_manifest.test.ts still targets ui-modernization and is not re-pointed", () => {
    const src = readFileSync(path.join(process.cwd(), "tests", "unit", "evidence_manifest.test.ts"), "utf8");
    expect(src).toContain('"ui-modernization"');
    expect(src).not.toContain("mistral-redesign");
  });
});
