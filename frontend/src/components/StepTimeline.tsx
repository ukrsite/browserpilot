import type { ReactNode } from "react";
import type { StepView } from "@/lib/schemas";

// Ordered step timeline (TC-2.2 / TC-19.9). All model/DOM-derived text renders as escaped text
// nodes only — the injection corpus stays inert here.
// ui-modernization S5: the trail lives in the shared .table-scroll utility (FR-72) so a long run
// scrolls without a page reload. The list DOM below is class-level only — selectors, chips and
// verdict text are byte-identical to base (FR-78): the rail utility adds no transition and the
// sticky-header rule in globals.css is scoped to descendant tables, so it never touches this ul.
export function StepTimeline({ steps }: { steps: StepView[] }): ReactNode {
  return (
    <div className="table-scroll" tabIndex={0}>
      {/* tabIndex above makes this capped-height wrapper a keyboard-reachable scroll region —
          axe scrollable-region-focusable (same fix as the approvals/audit/verification tables;
          the task list needs none — its row links already make the region reachable) */}
      <ul className="step-list" data-testid="step-list">
        {steps.map((s) => {
          const invalid = s.validation.result === "invalid";
          const target = (s.execution?.resolved_target ?? null) as { name?: string } | string | null;
          const targetName = typeof target === "object" && target !== null ? target.name ?? null : null;
          return (
            <li key={s.id} className={`${stepTone(s.state)}${invalid ? " invalid" : ""}`}>
              <p>
                <span className="seq">#{s.seq}</span>
                <code className="chip mono">{s.action_type}</code>
                <span className="muted">{s.state}</span>
                {invalid ? <span className="badge badge-err">Validation failed</span> : null}
              </p>
              {s.rationale ? <p className="muted">{s.rationale}</p> : null}
              {s.validation.errors.length > 0 ? (
                <ul>
                  {s.validation.errors.map((e, i) => (
                    <li key={i} className="invalid">
                      {typeof e === "string" ? e : renderError(e)}
                    </li>
                  ))}
                </ul>
              ) : null}
              {targetName ? (
                <p className="muted">
                  target <code>{targetName}</code>
                </p>
              ) : null}
              {s.approval ? (
                <p>
                  approval&nbsp;
                  <a href={`/approvals/${s.approval.id}`}>{s.approval.status}</a>
                </p>
              ) : null}
              {s.snapshot_sha256 ? (
                <p className="muted">
                  snapshot <code className="mono">{s.snapshot_sha256.slice(0, 16)}</code>
                </p>
              ) : null}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

function renderError(e: unknown): string {
  if (e && typeof e === "object") {
    const rec = e as Record<string, unknown>;
    const msg = rec.message ?? rec.code ?? JSON.stringify(rec);
    return typeof msg === "string" ? msg : JSON.stringify(msg);
  }
  return String(e);
}

function stepTone(state: string): string {
  if (state === "executed" || state === "done" || state === "complete" || state === "succeeded") return "rail-ok";
  if (state === "failed" || state === "error") return "rail-err";
  if (state === "awaiting_approval") return "rail-warn";
  if (state === "proposed") return "rail-proposed";
  return "rail-info";
}
