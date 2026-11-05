import type { ReactNode } from "react";
import type { PollStatus as PollState } from "@/lib/usePolling";

// The live/reconnecting indicator for polled views (TC-2.2 / TC-23.2). role=status, explicit
// aria-live so the keyboard/a11y spec locator resolves on it.
export function PollStatus({ state }: { state: PollState }): ReactNode {
  if (state === "stopped") return null;
  return (
    <span
      data-testid="poll-status"
      role="status"
      aria-live="polite"
      className={`poll-status ${state === "live" ? "live" : "reconnecting"}`}
    >
      {state === "live" ? "Live" : "Reconnecting…"}
    </span>
  );
}
