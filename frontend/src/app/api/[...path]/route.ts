// Same-origin API proxy (plan S8): the browser only ever talks to this frontend, and the frontend
// server-side forwards to the internal api service. The forwarded Origin is rewritten to the
// configured public origin because the api enforces Origin == BP_API_PUBLIC_ORIGIN on mutations
// (CSRF) while the console runs on a Docker-assigned host port. Credentials and the small header
// allowlist are passed through; everything else is dropped.
import type { NextRequest } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

const FORWARDED_REQ = ["cookie", "content-type", "idempotency-key", "x-csrf-token"] as const;
const FORWARDED_RES = ["content-disposition", "location", "x-total-events", "idempotent-replay"] as const;

async function handle(req: NextRequest, ctx: { params: Promise<{ path: string[] }> }): Promise<Response> {
  const { path } = await ctx.params;
  const base = process.env.API_INTERNAL_ORIGIN ?? "http://api:8000";
  const publicOrigin = process.env.NEXT_PUBLIC_API_ORIGIN ?? "http://localhost:3000";
  // the catch-all strips the leading /api segment; the backend mounts its routers under /api/...,
  // so re-attach it here or every proxied call 404s upstream
  const target = `${base}/api/${(path ?? []).map(encodeURIComponent).join("/")}${new URL(req.url).search}`;

  const headers: Record<string, string> = { origin: publicOrigin };
  for (const name of FORWARDED_REQ) {
    const v = req.headers.get(name);
    if (v !== null) headers[name] = v;
  }
  const init: RequestInit = { method: req.method, headers, cache: "no-store", redirect: "manual" };
  if (req.method !== "GET" && req.method !== "HEAD") {
    init.body = await req.arrayBuffer();
    (init as RequestInit & { duplex: "half" }).duplex = "half";
  }

  let upstream: Response;
  try {
    upstream = await fetch(target, init);
  } catch {
    return Response.json(
      { error: { code: "UPSTREAM_UNREACHABLE", message: "The API service is unreachable.", reason_code: null, details: {} } },
      { status: 502 },
    );
  }

  const out = new Headers();
  const ct = upstream.headers.get("content-type");
  if (ct) out.set("content-type", ct);
  for (const name of FORWARDED_RES) {
    const v = upstream.headers.get(name);
    if (v !== null) out.set(name, v);
  }
  for (const cookie of upstream.headers.getSetCookie()) out.append("set-cookie", cookie);
  out.set("cache-control", "no-store");
  if (upstream.status === 307 || upstream.status === 308) out.set("location", upstream.headers.get("location") ?? "/");
  const body = upstream.status === 204 || upstream.status === 304 ? null : upstream.body;
  return new Response(body, { status: upstream.status, statusText: upstream.statusText, headers: out });
}

export { handle as GET, handle as POST, handle as PUT, handle as PATCH, handle as DELETE };
