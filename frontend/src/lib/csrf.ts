// CSRF token cache (plan S8 file; declared sensitive-path module). Populated by the session read
// path (lib/session via GET /auth/session) and attached by the API client to every mutating
// request; the same-origin proxy forwards the header. The value is a per-session token, never
// credential material.
let csrfToken: string | null = null;

export const CSRF_HEADER = "x-csrf-token";

export function setCsrf(token: string | null): void {
  csrfToken = token;
}

export function csrfValue(): string | null {
  return csrfToken;
}
