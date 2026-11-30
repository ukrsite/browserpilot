// Generates frontend/tests/unit/fixtures/mock_freeze_726ed3f.json: the committed, durable anchor for the
// mock-app freeze guard ([TC-7.2], mistral-redesign). The manifest records, for each of the 15 mock-app
// templates at base commit 726ed3f, the sha256 of its style-stripped content, plus the sha256 of
// base.html's single <style> block, so CI (which clones at depth 1 and lacks 726ed3f) can run the guard
// without git history.
//
// Usage: node frontend/tests/tools/gen_mock_freeze_manifest.mjs [--out <path>]
// Needs a checkout that still has commit 726ed3f. The ONLY input is `git cat-file -p 726ed3f:<path>`
// (tree listing and blobs); worktree files are never read. If the base is absent or the template listing
// is not exactly 15 blobs it exits non-zero and writes nothing. Output is deterministic (no timestamps,
// no absolute paths).
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";
import { URL, fileURLToPath } from "node:url";

const ROOT = fileURLToPath(new URL("../../..", import.meta.url));
const BASE = "726ed3f";
const TEMPLATES_REL = "mock_app/src/mock_app/ui/templates";
const BASE_HTML_REL = `${TEMPLATES_REL}/base.html`;
const GENERATOR_REL = "frontend/tests/tools/gen_mock_freeze_manifest.mjs";
const DEFAULT_OUT = path.join(ROOT, "frontend/tests/unit/fixtures/mock_freeze_726ed3f.json");
const STYLE_RE_SOURCE = "<style\\b[^>]*>[\\s\\S]*?<\\/style>";
const STYLE_RE_FLAGS = "gi";

function fail(msg) {
  process.stderr.write(`gen_mock_freeze_manifest: ${msg}\n`);
  process.exit(1);
}

function catFile(rel) {
  const r = spawnSync("git", ["cat-file", "-p", `${BASE}:${rel}`], {
    cwd: ROOT,
    encoding: "utf8",
    maxBuffer: 64 * 1024 * 1024,
  });
  if (r.error || r.status !== 0) fail(`git cat-file -p ${BASE}:${rel} failed (base commit absent?)`);
  return r.stdout;
}

const sha256 = (s) => createHash("sha256").update(s, "utf8").digest("hex");
const styleRe = () => new RegExp(STYLE_RE_SOURCE, STYLE_RE_FLAGS);

let outPath = DEFAULT_OUT;
const argv = process.argv.slice(2);
for (let i = 0; i < argv.length; i++) {
  if (argv[i] === "--out" && argv[i + 1] !== undefined) outPath = path.resolve(argv[++i]);
  else fail(`unknown argument: ${argv[i]}`);
}

const blobs = catFile(TEMPLATES_REL)
  .split("\n")
  .filter(Boolean)
  .map((line) => line.match(/^\d+ (\w+) [0-9a-f]+\t(.+)$/));
if (blobs.some((m) => m === null) || blobs.length !== 15 || !blobs.every((m) => m[1] === "blob")) {
  fail("templates listing at base is not exactly 15 blob entries");
}
const names = blobs.map((m) => m[2]).sort();

const baseHtml = catFile(BASE_HTML_REL);
const baseStyleBlocks = baseHtml.match(styleRe()) ?? [];

const manifest = {
  base: BASE,
  generator: GENERATOR_REL,
  templatesDir: TEMPLATES_REL,
  stripRegex: { source: STYLE_RE_SOURCE, flags: STYLE_RE_FLAGS },
  baseStyleBlocks: baseStyleBlocks.length,
  baseStyleBlockSha256: sha256(baseStyleBlocks[0] ?? ""),
  templates: names.map((n) => {
    const rel = `${TEMPLATES_REL}/${n}`;
    return { path: rel, strippedSha256: sha256(catFile(rel).replace(styleRe(), "")) };
  }),
};

const tmp = `${outPath}.tmp-${process.pid}`;
fs.writeFileSync(tmp, `${JSON.stringify(manifest, null, 2)}\n`);
fs.renameSync(tmp, outPath);
