// [TC-11.9] — `make lint` and the frontend typecheck/build pass at HEAD (AC-47). Tagged carrier so
// the gate-command TC is collectable in the junit report. No stack needed.
import { execFileSync } from "node:child_process";
import path from "node:path";
import { describe, test } from "vitest";

const ROOT = path.resolve(process.cwd(), "..");
const TEN_MIN = 10 * 60 * 1000;
const run = (cmd: string, args: string[]): void => {
  execFileSync(cmd, args, { cwd: ROOT, stdio: "pipe", maxBuffer: 256 * 1024 * 1024 });
};

describe("[TC-11.9] gate commands at HEAD", () => {
  test("[TC-11.9] make lint exits 0", () => run("make", ["lint"]), TEN_MIN);
  test(
    "[TC-11.9] npm --prefix frontend run typecheck exits 0",
    () => run("npm", ["--prefix", "frontend", "run", "typecheck"]),
    TEN_MIN,
  );
  test(
    "[TC-11.9] npm --prefix frontend run build exits 0",
    () => run("npm", ["--prefix", "frontend", "run", "build"]),
    TEN_MIN,
  );
});
