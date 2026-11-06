import type { ReactNode } from "react";
// FR-48 failure reason presentation: the machine code stays verifiable, the detail is human text.
export function Fr48Code({ code, detail }: { code: string; detail?: string | null }): ReactNode {
  return (
    <span className="row">
      <code data-testid="fr48-code" className="chip">{code}</code>
      {detail ? <span className="muted">{detail}</span> : null}
    </span>
  );
}
