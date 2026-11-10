import { expect, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import fs from "node:fs";
import path from "node:path";

// Playwright transpiles specs to CommonJS for this package (no "type": "module"), so import.meta
// is unavailable here — walk up from the process cwd (the frontend package) to the repo root.
export const REPO = path.resolve(fs.realpathSync(process.cwd()), "..");
export const UI_URL = process.env.BP_UI_URL ?? "";
if (!UI_URL) throw new Error("BP_UI_URL is not set — run via `make up-test` then the playwright suite");
// Passwords are per tests/fixtures/compose-test.env, exported by the suite runner (make / pytest
// wrapper) as BP_UI_PASSWORD_OLIVIA / BP_UI_PASSWORD_RITA. Never hardcode or read secret files here.
export const OLIVIA_PASSWORD: string = mustEnv("BP_UI_PASSWORD_OLIVIA");
export const RITA_PASSWORD: string = mustEnv("BP_UI_PASSWORD_RITA");
function mustEnv(name: string): string {
  const v = process.env[name];
  if (!v) {
    throw new Error(
      `${name} must be exported before running the UI suite (source it from ` +
        "tests/fixtures/compose-test.env in the runner, not in this file)",
    );
  }
  return v;
}

/** Seed a named ui_seed state; returns the ids JSON the tool printed. */
export function seed(state: string): Record<string, never> {
  const out = execFileSync("uv", ["run", "python", "-m", "tests.fixtures.ui_seed", state], {
    cwd: REPO,
    encoding: "utf8",
    env: { ...process.env },
    maxBuffer: 32 * 1024 * 1024,
  });
  const line = out.trimEnd().split("\n").filter((l) => l.trim().startsWith("{")).at(-1);
  if (!line) throw new Error(`ui_seed ${state} printed no JSON`);
  // ui_seed prints state runs as {"state","seconds","ids":{...}} — the ids document is nested;
  // subcommand handlers (clock-shift etc.) print flat. Unwrap when the envelope is present.
  const parsed = JSON.parse(line) as { ids?: Record<string, never> };
  return (parsed && typeof parsed === "object" && "ids" in parsed ? parsed.ids : parsed) as Record<string, never>;
}

export function runSeed(args: string[]): string {
  return execFileSync("uv", ["run", "python", "-m", "tests.fixtures.ui_seed", ...args], {
    cwd: REPO,
    encoding: "utf8",
    env: { ...process.env },
    maxBuffer: 32 * 1024 * 1024,
  });
}

export async function login(page: Page, username: string, password: string): Promise<void> {
  // "load", not "domcontentloaded": a cold-context first paint can expose the SSR'd form before
  // React's submit handler is attached, and the click then submits natively as a GET with the
  // credentials in the query string (observed in the load_failures batch, run 2). load waits for
  // the chunk scripts to have run, so hydration has begun before we interact.
  await page.goto(`${UI_URL}/login`, { waitUntil: "load" });
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /^Log in/ }).click();
  await page.waitForURL(/\/tasks$/, { timeout: 15_000 });
}

/** Operator (olivia) session via the UI form — the flow real users take. */
export async function loginOperator(page: Page): Promise<void> {
  await login(page, "olivia", OLIVIA_PASSWORD);
}

/** Auditor (rita) session: login through the API on the frontend's same-origin /api proxy (the api
 *  container publishes no host port by design), then set the returned session cookie on the UI
 *  origin so the browser carries it to every subsequent page navigation. */
export async function loginAuditor(page: Page): Promise<void> {
  const api = apiBase();
  const post = () =>
    fetch(`${api}/api/auth/login`, {
      method: "POST",
      headers: { "content-type": "application/json", origin: "http://localhost:3000", connection: "close" },
      body: JSON.stringify({ username: "rita", password: RITA_PASSWORD }),
    });
  // the connection:close hint sidesteps Node's pooled keep-alive sockets; a socket-level throw can
  // still happen when the server FINs an idle pooled connection mid-test-gap (run 5's "other side
  // closed" on TC-1.3) — one fresh attempt is the honest remedy, never for an HTTP status error
  let res: Awaited<ReturnType<typeof post>>;
  try {
    res = await post();
  } catch {
    res = await post();
  }
  if (res.status !== 200) throw new Error(`auditor api login failed: ${res.status} ${(await res.text()).slice(0, 200)}`);
  const setCookie = res.headers.getSetCookie()[0];
  const value = (setCookie ?? "").split(";")[0];
  if (!value.startsWith("bp_session=")) throw new Error(`no session cookie in: ${setCookie}`);
  const host = new URL(UI_URL).hostname;
  await page.context().addCookies([{ name: "bp_session", value: value.slice("bp_session=".length), url: UI_URL }]);
  void host;
}

/** Base URL for direct API fetches from the suite: the frontend's same-origin /api proxy — the api
 *  container publishes no host port in the test compose (only frontend, wire-mock, tap and
 *  mock-app do), and the proxy is the sanctioned path for everything, tests included. */
export function apiBase(): string {
  return UI_URL;
}

/** Assert zero mutating controls: no enabled button/link that changes server state. */
export async function expectReadOnly(page: Page): Promise<void> {
  const controls = page.locator(
    "button:not([disabled]), a[href*='/decision'], a[href*='/cancel'], form button[type='submit'], form",
  );
  await expect(controls).toHaveCount(0);
}
