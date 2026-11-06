import type { ReactNode } from "react";

// A [secret:<ref>] value is rendered as a chip naming the indirection — the resolved secret never
// appears in the DOM (TC-6.25 / TC-20.11); it is held by the worker and referenced by name only.
export function SecretChip({ refName }: { refName: string }): ReactNode {
  return (
    <span className="chip mono secret" data-testid="secret-chip" title="value held by the worker, never displayed">
      secret&nbsp;·&nbsp;{refName}
    </span>
  );
}
