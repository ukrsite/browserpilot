import { execFileSync } from "node:child_process";
import { readFileSync } from "node:fs";

// Resolves the Docker-assigned host port of the frontend service (plan decision D-4:
// `127.0.0.1::3000`, never a fixed port) and publishes BP_UI_URL for every spec.
export default async function globalSetup(): Promise<void> {
  const proj = process.env.COMPOSE_PROJECT_NAME;
  if (!proj) {
    throw new Error("COMPOSE_PROJECT_NAME must be set to run the UI specs (make up-ui first)");
  }
  const repo = process.cwd().endsWith("frontend") ? ".." : ".";
  const out = execFileSync(
    "docker",
    [
      "compose",
      "-p",
      proj,
      "--env-file",
      `${repo}/tests/fixtures/compose-test.env`,
      "-f",
      `${repo}/docker-compose.yml`,
      "-f",
      `${repo}/docker-compose.test.yml`,
      "-f",
      `${repo}/docker-compose.ui.yml`,
      "port",
      "frontend",
      "3000",
    ],
    { encoding: "utf8" },
  ).trim();
  const line = out.split("\n")[0];
  const [host, port] = line.split(":");
  if (!host || !port) throw new Error(`could not resolve the frontend host port from: ${out}`);
  process.env.BP_UI_URL = `http://${host}:${port}`;

  // Synthetic test passwords: exported for the specs as BP_UI_PASSWORD_* from the committed CI
  // fixture file (never hardcoded in test code). Values already present in the environment win.
  if (!process.env.BP_UI_PASSWORD_OLIVIA || !process.env.BP_UI_PASSWORD_RITA) {
    const vars = Object.fromEntries(
      readFileSync(`${repo}/tests/fixtures/compose-test.env`, "utf8")
        .split("\n")
        .map((l) => l.match(/^([A-Z_][A-Z0-9_]*)=(.*)$/))
        .filter((m): m is RegExpMatchArray => m !== null)
        .map((m) => [m[1], m[2]]),
    );
    if (!process.env.BP_UI_PASSWORD_OLIVIA && vars.BP_TEST_OPERATOR_PASSWORD) {
      process.env.BP_UI_PASSWORD_OLIVIA = vars.BP_TEST_OPERATOR_PASSWORD;
    }
    if (!process.env.BP_UI_PASSWORD_RITA && vars.BP_TEST_AUDITOR_PASSWORD) {
      process.env.BP_UI_PASSWORD_RITA = vars.BP_TEST_AUDITOR_PASSWORD;
    }
  }
}
