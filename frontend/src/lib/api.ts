// Same-origin API client. Every request goes to `/api/*` and is forwarded by the server-side
// route handler to the internal api service (contract C12: no direct browser→api origin, and the
// only NEXT_PUBLIC_* variable is NEXT_PUBLIC_API_ORIGIN, used server-side for the Origin rewrite).
import { z } from "zod";

export class ApiFailure extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly reasonCode: string | null = null,
    readonly details: Record<string, unknown> = {},
  ) {
    super(message);
    this.name = "ApiFailure";
  }
}

// module-level CSRF token cache — populated by the session provider (GET /api/auth/session)
let csrfToken: string | null = null;
export function setCsrf(token: string | null): void {
  csrfToken = token;
}
export function csrfValue(): string | null {
  return csrfToken;
}

const ENVELOPE = z.object({
  error: z.object({
    code: z.string(),
    message: z.string().nullable().optional(),
    reason_code: z.string().nullable().optional(),
    details: z.record(z.unknown()).optional(),
  }),
});

export interface RequestOptions {
  method?: "GET" | "POST" | "DELETE";
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

/** Fetch a JSON response; throws ApiFailure on any non-2xx (envelope-aware, with fallbacks). */
export async function apiFetch(path: string, opts: RequestOptions = {}): Promise<unknown> {
  const headers: Record<string, string> = { ...opts.headers };
  if (opts.body !== undefined) headers["content-type"] = "application/json";
  if (csrfToken && opts.method && opts.method !== "GET") headers["x-csrf-token"] = csrfToken;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method: opts.method ?? "GET",
      headers,
      body: opts.body === undefined ? undefined : JSON.stringify(opts.body),
      signal: opts.signal,
      cache: "no-store",
    });
  } catch {
    throw new ApiFailure(0, "NETWORK_ERROR", "The console cannot reach the API.");
  }
  if (res.ok) {
    if (res.status === 204) return null;
    return res.json();
  }
  let code = "ERROR";
  let message = `Request failed (${res.status}).`;
  let reason: string | null = null;
  let details: Record<string, unknown> = {};
  try {
    const parsed = ENVELOPE.safeParse(await res.json());
    if (parsed.success) {
      code = parsed.data.error.code;
      message = parsed.data.error.message ?? message;
      reason = parsed.data.error.reason_code ?? null;
      details = parsed.data.error.details ?? {};
    }
  } catch {
    /* non-JSON error body: keep the generic message */
  }
  throw new ApiFailure(res.status, code, message, reason, details);
}

export async function apiJson<T>(schema: z.ZodType<T>, path: string, opts: RequestOptions = {}): Promise<T> {
  return schema.parse(await apiFetch(path, opts));
}

/** POST helper that surfaces failures as ApiFailure with the raw text for download flows. */
export async function apiDownload(path: string, filename: string): Promise<void> {
  const res = await fetch(`/api${path}`, { cache: "no-store" });
  if (!res.ok) throw new ApiFailure(res.status, "EXPORT_FAILED", "The export could not be generated.");
  const blob = await res.blob();
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
