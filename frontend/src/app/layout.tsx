import type { ReactNode } from "react";
import "./globals.css";
import { SessionProvider } from "@/components/SessionProvider";
import { Nav } from "@/components/Nav";
import { ViewTransition } from "./ViewTransition";

// Nonce-based CSP requires per-request SSR (Next applies the request CSP's nonce to its injected
// scripts only at render time), so every page under this layout renders dynamically.
export const dynamic = "force-dynamic";

export const metadata = {
  title: "BrowserPilot console",
  description: "Operator and auditor console for BrowserPilot tasks, approvals and the audit trail.",
};

export default function RootLayout({ children }: { children: ReactNode }): ReactNode {
  return (
    <html lang="en">
      <body>
        <SessionProvider>
          <ViewTransition>
          {/* Nav renders AFTER main in the DOM (lifted visually on top by the flex `order` rule in
              globals.css) so the tab sequence runs skip link → content → nav last — the FR-77
              invariant: TC-23.1 (mvp), re-asserted by ui-modernization TC-1.4. */}
          <div className="shell">
            <main id="main">{children}</main>
            <Nav />
          </div>
          </ViewTransition>
        </SessionProvider>
      </body>
    </html>
  );
}
