import type { ReactNode } from "react";

// Single live region per page (TC-20.9, TC-20.10): success lines announce politely, failures as
// alerts. Empty state renders nothing.
export function Announcer({ message, tone = "status" }: { message: string | null; tone?: "status" | "alert" }): ReactNode {
  if (!message) return null;
  return (
    <div role={tone} aria-live={tone === "alert" ? "assertive" : "polite"} className={tone === "alert" ? "error-banner" : "live-region"}>
      {message}
    </div>
  );
}
