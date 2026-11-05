import type { NextConfig } from "next";

// Security headers for every response (C-12, plan S8). The CSP itself lives in middleware.ts,
// which generates the per-request nonce Next applies to its injected scripts — a static placeholder
// here is never substituted. These headers() cover what middleware skips: the API proxy responses
// and static assets get the sniffing and referrer hardeners. No inline styles or style attributes
// are used anywhere, so style-src is fully covered by default-src 'self' in the middleware CSP.
const nextConfig: NextConfig = {
  output: "standalone",
  reactStrictMode: true,
  poweredByHeader: false,
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
        ],
      },
    ];
  },
};

export default nextConfig;
