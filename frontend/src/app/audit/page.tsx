"use client";
// Audit trail (TC-21.x): the append-only hash chain with event-type and task filters, payloads
// rendered as escaped text (hostile values never execute, TC-S.28), and — operator-only — the
// JSON export button (auditor mode keeps this page free of mutating controls).
import { Suspense, useEffect, useState, type ReactNode } from "react";
import { usePathname, useSearchParams } from "next/navigation";
import { apiJson, apiDownload, ApiFailure } from "@/lib/api";
import { AuditList, type AuditEvent } from "@/lib/schemas";
import { fmtDateTime, scalarText } from "@/lib/format";
import { useSession } from "@/components/SessionProvider";

const EVENT_TYPES = [
  "task.created",
  "task.state_changed",
  "task.flagged_for_review",
  "step.created",
  "step.validated",
  "step.executed",
  "approval.requested",
  "approval.decided",
  "approval.expired",
  "verification.started",
  "verification.completed",
  "safety.violation",
  "audit.exported",
];

function Trail(): ReactNode {
  const pathname = usePathname();
  const search = useSearchParams();
  const { session } = useSession();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";
  const eventType = search.get("event_type") ?? "";
  const taskId = search.get("task_id") ?? "";
  const [events, setEvents] = useState<AuditEvent[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    const q = new URLSearchParams();
    if (eventType) q.set("event_type", eventType);
    if (taskId) q.set("task_id", taskId);
    apiJson(AuditList, `/audit${q.size ? `?${q.toString()}` : ""}`)
      .then((l) => {
        if (!active) return;
        setEvents(l.items);
        setFailed(null);
      })
      // Gate 8: an unreachable audit trail must never render as an empty one (TC-21.x). Drop any
      // previously loaded rows too — stale rows under a new filter would read as its results.
      .catch((e: unknown) => {
        if (!active) return;
        setEvents(null);
        setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
      });
    return () => {
      active = false;
    };
    // attempt in the deps: the Retry button re-runs this same fetch — no reload, no new endpoint
  }, [eventType, taskId, attempt]);

  function navigate(nextEvent: string): void {
    const q = new URLSearchParams();
    if (nextEvent) q.set("event_type", nextEvent);
    if (taskId) q.set("task_id", taskId);
    window.location.assign(`${pathname}${q.size ? `?${q.toString()}` : ""}`);
  }

  async function doExport(): Promise<void> {
    setExporting(true);
    setExportError(null);
    try {
      await apiDownload("/audit/export", `audit-${new Date().toISOString().slice(0, 10)}.json`);
    } catch (e) {
      setExportError(e instanceof ApiFailure ? e.message : "Export failed.");
    } finally {
      setExporting(false);
    }
  }

  const options = eventType && !EVENT_TYPES.includes(eventType) ? [...EVENT_TYPES, eventType] : EVENT_TYPES;

  return (
    <div className="stack">
      <h1>Audit trail</h1>
      <p className="muted">
        Append-only hash chain — each row carries the 64-hex SHA-256 digest of its payload, linked
        to the previous row.
      </p>
      <p className="row">
        <label htmlFor="event-type">Event type</label>{" "}
        <select id="event-type" className="filter-pill" defaultValue={eventType} onChange={(e) => navigate(e.target.value)}>
          <option value="">All events</option>
          {options.map((t) => (
            <option key={t} value={t}>
              {t}
            </option>
          ))}
        </select>
        {taskId ? (
          <span className="chip mono">task&nbsp;{taskId.slice(0, 8)}</span>
        ) : null}
        {isOperator ? (
          <button type="button" disabled={exporting} onClick={() => void doExport()}>
            Export JSON
          </button>
        ) : null}
      </p>
      {exportError ? (
        <p role="alert" className="error-banner">
          {exportError}
        </p>
      ) : null}
      {/* Tri-state chain (ui-modernization S6): failed → named error state with a working Retry;
          pending → aria-busy skeleton; empty → the scope-aware empty line (literal unchanged,
          TC-21.x/TC-S.28 evidence); content → the table inside the sticky-header scroll surface.
          Exactly one of the four branches renders — a failed load never masquerades as empty. */}
      {failed ? (
        <>
          <p role="alert" className="error-banner error-state">
            <code className="chip">{failed}</code> The console could not load the audit trail — this is
            not an empty trail. Check that the API is reachable, then retry.
          </p>
          {/* Retry as a sibling, not inside the live region — the announcement stays the message,
              matching every other console error state (ui-modernization Gate 2 M2). */}
          <p className="row">
            <button
              type="button"
              onClick={() => {
                setFailed(null);
                setAttempt((a) => a + 1);
              }}
            >
              Retry
            </button>
          </p>
        </>
      ) : !events ? (
        <div className="skeleton skeleton-list" aria-busy="true" />
      ) : events.length === 0 ? (
        <p className="muted empty-state">No audit events match.</p>
      ) : (
        // tabIndex makes the capped-height wrapper a keyboard-reachable scroll region —
        // axe scrollable-region-focusable (the trail can far exceed the 70vh cap)
        <div className="table-scroll" tabIndex={0}>
          <table className="grid audit-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>Actor</th>
                <th>Event</th>
                <th>Payload</th>
                <th>Hash</th>
              </tr>
            </thead>
            <tbody>
              {events.map((e) => (
                <tr key={e.id}>
                  <td className="mono nowrap">{fmtDateTime(e.created_at)}</td>
                  <td className="nowrap">{e.actor_user?.username ?? e.actor}</td>
                  <td>
                    <code className="mono">{e.event_type}</code>
                  </td>
                  <td>
                    <PayloadView payload={e.payload} />
                  </td>
                  <td>
                    <code className="mono">{e.hash}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// Payload values are untrusted (model output, DOM-derived strings): rendered as plain text nodes,
// never markup, never hrefs (TC-S.28).
function PayloadView({ payload }: { payload: Record<string, unknown> }): ReactNode {
  const entries = Object.entries(payload);
  if (entries.length === 0) return <span className="muted">—</span>;
  return (
    <span className="row">
      {entries.map(([k, v]) => (
        <span key={k} className="chip">
          <code className="mono">{k}</code>
          <span>
            {v !== null && typeof v === "object" ? JSON.stringify(v) : scalarText(v)}
          </span>
        </span>
      ))}
    </span>
  );
}

export default function AuditPage(): ReactNode {
  return (
    <Suspense fallback={<div className="skeleton skeleton-list" aria-busy="true" />}>
      <Trail />
    </Suspense>
  );
}
