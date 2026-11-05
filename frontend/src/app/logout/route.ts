// GET /logout — a plain navigable link does a server-side mutation with the caller's CSRF token
// resolved from their own session. Auditor pages must contain zero buttons and zero forms
// (TC-23.1 / TC-20.7), so "Log out" is a link to this route, not a form post.
import { NextResponse, type NextRequest } from "next/server";

export const runtime = "nodejs";

export async function GET(req: NextRequest): Promise<Response> {
  const base = process.env.API_INTERNAL_ORIGIN ?? "http://api:8000";
  const publicOrigin = process.env.NEXT_PUBLIC_API_ORIGIN ?? "http://localhost:3000";
  const cookie = req.headers.get("cookie") ?? "";
  const headers = { cookie, origin: publicOrigin } as Record<string, string>;
  try {
    const s = await fetch(`${base}/api/auth/session`, { headers, cache: "no-store" });
    if (s.ok) {
      const csrf = (await s.json())?.csrf_token;
      if (typeof csrf === "string") headers["x-csrf-token"] = csrf;
      await fetch(`${base}/api/auth/logout`, { method: "POST", headers, cache: "no-store" });
    }
  } catch {
    /* best-effort: the cookie is cleared locally regardless */
  }
  // Relative Location on purpose: the standalone Node server can build req.url from its bind
  // address (http://0.0.0.0:3000/…), which would emit an unreachable absolute redirect — a Link
  // prefetch of /logout then trips CSP connect-src and leaves Next's client router stuck in a
  // pending fallback navigation, silently swallowing every later router.replace.
  const res = NextResponse.redirect(new URL("/login", req.url));
  res.headers.set("location", "/login");
  res.cookies.delete("bp_session");
  return res;
}
