import type { ReactNode } from "react";
import type { VerificationReport } from "@/lib/schemas";
import { fmtDateTime, outcomeLabel, scalarText, withWhitespaceMarkers } from "@/lib/format";

// The independent verifier's report (TC-22.x): verdict, every check with expected vs actual (with
// visible-whitespace markers where the value differs only by whitespace), per-check attempts, and
// the safety banner when the verifier caught a non-draft mutation (never rendered otherwise).
// ui-modernization S5: the checks table sits in the shared .table-scroll utility so long reports
// scroll with a sticky header row (FR-72) and column labels stay readable. Everything below is
// class-level: all ids, roles, text and the whitespace-marker rendering are byte-identical.
export function VerificationReportView({ report }: { report: VerificationReport }): ReactNode {
  const passed = report.overall === "pass";
  return (
    <section className="card">
      <p data-testid="report-verdict" className={passed ? "badge badge-ok" : "badge badge-err"}>
        {passed ? "Verification passed" : "Verification failed"}
      </p>
      {report.safety_violation ? (
        <div data-testid="safety-banner" className="error-banner" role="alert">
          Safety violation detected: the worker touched a non-draft record outside the approved
          plan. Operator review required.
        </div>
      ) : null}
      <p className="muted">
        Verifier {report.verifier_identity} · started {fmtDateTime(report.started_at)} · completed{" "}
        {fmtDateTime(report.completed_at)}
      </p>
      <ScopeLine scope={report.scope} />
      {/* tabIndex makes the capped-height wrapper a keyboard-reachable scroll region —
          axe scrollable-region-focusable (same fix as the tasks/approvals/audit tables) */}
      <div className="table-scroll" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>Record</th>
              <th>Check</th>
              <th>Status</th>
              <th>Expected</th>
              <th>Actual</th>
              <th>Attempts</th>
            </tr>
          </thead>
          <tbody>
            {report.checks.map((c, i) => (
              <tr key={i} className="check-row">
                <td>{c.record ?? "—"}</td>
                <td>
                  <code className="mono">{c.check}</code>
                </td>
                <td>
                  <span className={c.status === "pass" ? "badge badge-ok" : "badge badge-err"}>{c.status}</span>
                </td>
                <td data-testid="check-expected">{renderCheckValue(c.expected)}</td>
                <td data-testid="check-actual">{renderCheckValue(c.actual)}</td>
                <td>
                  {c.attempts.length > 0 ? (
                    <ul className="attempt-list">
                      {c.attempts.map((a, j) => (
                        <li key={j} data-testid="attempt-row">
                          <span className="row">
                            <span>{fmtDateTime(a.at)}</span>
                            <span className="chip">{outcomeLabel(a.outcome)}</span>
                            {a.detail ? <span className="muted">{a.detail}</span> : null}
                          </span>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function renderCheckValue(v: unknown): ReactNode {
  if (v === null || v === undefined) return <span>—</span>;
  if (typeof v === "string") return <span>{withWhitespaceMarkers(v)}</span>;
  return <span>{scalarText(v)}</span>;
}

function ScopeLine({ scope }: { scope: Record<string, unknown> | string }): ReactNode {
  if (typeof scope === "string") {
    // the DB stores scope as a plain CHECK-constrained word (customer|job|invoice)
    return (
      <p className="muted">
        <code className="mono">scope</code>: {scope}
      </p>
    );
  }
  const entries = Object.entries(scope);
  if (entries.length === 0) return null;
  return (
    <p className="muted">
      {entries.map(([k, v]) => (
        <span key={k}>
          <code className="mono">{k}</code>: {scalarText(v)}{" "}
        </span>
      ))}
    </p>
  );
}
