"use client";
// Approval queue (TC-20.3/4/7): every row links to its detail page; the queue itself carries zero
// mutating controls for both roles (decisions live on the detail card). A ?status= filter passes
// through; an unknown value is refused by the API and echoed here by name.
// ui-modernization S4: first-fetch skeleton (FR-73), .table-scroll sticky rails (FR-72), tri-state
// utilities (FR-74/75) — a failed load shows the error fingerprint with fix copy and a retry
// (state-bump re-run of the fetch effect; no polling, never location.reload()); the retry control
// exists ONLY in the failed branch, so success and skeleton states keep zero buttons/forms.
import { Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { apiJson, ApiFailure } from "@/lib/api";
import { ApprovalList, type ApprovalView } from "@/lib/schemas";
import { ApprovalBadge } from "@/components/StatusBadge";
import { APPROVAL_TONE, fmtDateTime } from "@/lib/format";

const STATUSES = ["pending", "approved", "rejected", "expired", "cancelled"] as const;

function Queue(): ReactNode {
  const pathname = usePathname();
  const search = useSearchParams();
  const statusParam = search.get("status");
  const [items, setItems] = useState<ApprovalView[] | null>(null);
  const [unknown, setUnknown] = useState<string | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  // retry = state bump that re-runs the fetch effect below (pages have no polling here)
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    let active = true;
    const qs = statusParam ? `?status=${encodeURIComponent(statusParam)}` : `?${STATUSES.map((s) => `status=${s}`).join("&")}`;
    // Gate 8: an unreachable queue must never render as a clear one — an operator who is shown
    // "nothing pending" during an outage stops watching the approval gate (TC-20.x).
    const fail = (e: unknown): void => {
      if (!active) return;
      setItems(null);
      setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
    };
    apiJson(ApprovalList, `/approvals${qs}`)
      .then((l) => {
        if (!active) return;
        setItems(l.items);
        setUnknown(null);
        setFailed(null);
      })
      .catch((e: unknown) => {
        if (!active) return;
        if (e instanceof ApiFailure && e.status === 422 && statusParam) {
          // the API refuses an unknown status by generic message — name the raw value here
          setUnknown(statusParam);
          apiJson(ApprovalList, `/approvals?${STATUSES.map((s) => `status=${s}`).join("&")}`)
            .then((l) => {
              if (!active) return;
              setItems(l.items);
              setFailed(null);
            })
            .catch(fail);
        } else {
          fail(e);
        }
      });
    return () => {
      active = false;
    };
  }, [statusParam, nonce]);

  const options = useMemo(() => STATUSES.join(", "), []);

  function retry(): void {
    setFailed(null);
    setNonce((n) => n + 1);
  }

  function onSelect(value: string): void {
    const q = new URLSearchParams();
    if (value) q.set("status", value);
    const task = search.get("task_id");
    if (task) q.set("task_id", task);
    window.location.assign(`${pathname}${q.size ? `?${q.toString()}` : ""}`);
  }

  return (
    <div className="stack">
      <h1>Approvals</h1>
      <p className="row">
        <label htmlFor="status-filter">Status</label>{" "}
        <select id="status-filter" className="filter-pill" defaultValue={statusParam ?? ""} onChange={(e) => onSelect(e.target.value)}>
          <option value="">All active and decided</option>
          {options.split(", ").map((s) => (
            <option key={s} value={s}>
              {s.charAt(0).toUpperCase() + s.slice(1)}
            </option>
          ))}
        </select>
      </p>
      {unknown ? (
        <p role="alert" className="error-banner">
          <code className="chip">INVALID_STATUS</code> Unknown approval status &ldquo;{unknown}&rdquo;.
        </p>
      ) : null}
      {failed ? (
        <>
          <p role="alert" className="error-banner error-state">
            <code className="chip">{failed}</code> The console could not load the approval queue — this is
            not a clear queue. Check that the API is reachable, then retry.
          </p>
          <p className="row">
            <button type="button" onClick={retry}>
              Retry
            </button>
          </p>
        </>
      ) : null}
      {!items ? (
        failed ? null : (
          <div className="skeleton skeleton-list" aria-busy="true" />
        )
      ) : items.length === 0 ? (
        <p className="muted empty-state">
          {statusParam && (STATUSES as readonly string[]).includes(statusParam)
            ? `No approvals with status "${statusParam}".`
            : "No active or decided approvals."}
        </p>
      ) : (
        // Row links already satisfy axe's scroll-region rule here; the tabIndex stays as a direct
        // keyboard hook for scrolling the region without entering a row (Gate 8 round-2 note).
        <div className="table-scroll" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>Task</th>
              <th>Kind</th>
              <th>Status</th>
              <th>Requested</th>
              <th>Decided / Expires</th>
            </tr>
          </thead>
          <tbody>
            {items.map((a) => (
              <tr key={a.id} className={`rail rail-${APPROVAL_TONE[a.status] ?? "neutral"}`}>
                <td>
                  <Link href={`/approvals/${a.id}`}>{a.summary ?? a.task_instruction_excerpt ?? "approval"}</Link>
                </td>
                <td>
                  <code className="mono">{a.kind}</code>
                </td>
                <td>
                  <ApprovalBadge status={a.status} />
                </td>
                <td className="mono">{fmtDateTime(a.requested_at)}</td>
                <td className="mono">{a.decided_at ? fmtDateTime(a.decided_at) : fmtDateTime(a.expires_at)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </div>
  );
}

export default function ApprovalsPage(): ReactNode {
  return (
    <Suspense fallback={<div className="skeleton skeleton-list" aria-busy="true" />}>
      <Queue />
    </Suspense>
  );
}
