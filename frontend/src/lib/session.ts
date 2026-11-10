// Session read path (plan S8 file; declared sensitive-path module): fetches the current session
// through the same-origin proxy and mirrors its CSRF token into lib/csrf. Routing policy (the
// expired-session bounce) stays with SessionProvider — this module only reads.
import { apiJson } from "./api";
import { setCsrf } from "./csrf";
import { SessionView } from "./schemas";

export type Session = { user: SessionView["user"] } | null;

export async function fetchSession(): Promise<Session> {
  const s = await apiJson(SessionView, "/auth/session");
  setCsrf(s.csrf_token);
  return { user: s.user };
}
