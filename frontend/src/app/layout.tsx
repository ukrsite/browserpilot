import type { ReactNode } from "react";
import "./globals.css";
import { SessionProvider } from "@/components/SessionProvider";
import { Nav } from "@/components/Nav";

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
          {/* Nav renders after main in the DOM (visually on top via flex order) so the tab order
              from the skip link reaches the table rows first — see TC-23.1. */}
          <div className="shell">
            <main id="main">{children}</main>
            <Nav />
          </div>
        </SessionProvider>
      </body>
    </html>
  );
}
