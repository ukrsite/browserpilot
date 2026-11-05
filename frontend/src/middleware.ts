import { NextResponse, type NextRequest } from "next/server";

// Security headers with a per-request CSP nonce (plan S8, C-12). Next.js does not substitute a
// placeholder inside a static headers() config, so the nonce is generated here: the CSP is set on
// the forwarded REQUEST header (during SSR Next extracts 'nonce-…' from it and applies the same
// nonce to every script/style it injects — root layout exports force-dynamic so every page renders
// per request) and on the RESPONSE header for the browser.
//
// The cookie-presence guard (TC-1.1) is unchanged: anonymous navigations to any console view
// redirect to /login. It is deliberately cheap — no network call at the edge; a cookie whose
// session the database rejected is handled client-side (401 on GET /api/auth/session →
// /login?reason=expired, TC-1.6#ui).
export function middleware(req: NextRequest): NextResponse {
  const nonce = Buffer.from(crypto.randomUUID()).toString("base64");
  const csp = [
    "default-src 'self'",
    `script-src 'self' 'nonce-${nonce}'`,
    "connect-src 'self'",
    "object-src 'none'",
    "base-uri 'none'",
    "frame-ancestors 'none'",
  ].join("; ");
  const path = req.nextUrl.pathname;
  let res: NextResponse;
  if (path.startsWith("/logout")) {
    // the logout route handler needs the request untouched, only the hardening headers below
    res = NextResponse.next();
  } else if (!req.cookies.get("bp_session")?.value && !path.startsWith("/login")) {
    res = NextResponse.redirect(new URL("/login", req.url));
  } else {
    const requestHeaders = new Headers(req.headers);
    requestHeaders.set("Content-Security-Policy", csp);
    res = NextResponse.next({ request: { headers: requestHeaders } });
  }
  res.headers.set("Content-Security-Policy", csp);
  res.headers.set("X-Content-Type-Options", "nosniff");
  res.headers.set("Referrer-Policy", "no-referrer");
  return res;
}

export const config = {
  // the api proxy is NOT guarded (clients need to see 401 JSON through the proxy untouched) and
  // static assets need no document hardening; every page route — /login included — gets the nonce
  matcher: ["/((?!api/|favicon.ico|robots.txt|_next/static|_next/image).*)"],
};
