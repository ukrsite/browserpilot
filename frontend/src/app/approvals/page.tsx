"use client";
// Approval queue (TC-20.3/4/7): every row links to its detail page; the queue itself carries zero
// mutating controls for both roles (decisions live on the detail card). A ?status= filter passes
// through; an unknown value is refused by the API and echoed here by name.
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
  }, [statusParam]);

  const options = useMemo(() => STATUSES.join(", "), []);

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
        <select id="status-filter" defaultValue={statusParam ?? ""} onChange={(e) => onSelect(e.target.value)}>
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
        <p role="alert" className="error-banner">
          <code className="chip">{failed}</code> The console could not load the approval queue — this is
          not a clear queue.
        </p>
      ) : null}
      {!items ? (
        failed ? null : (
          <p className="muted">Loading…</p>
        )
      ) : items.length === 0 ? (
        <p className="muted">
          {statusParam && (STATUSES as readonly string[]).includes(statusParam)
            ? `No approvals with status "${statusParam}".`
            : "No active or decided approvals."}
        </p>
      ) : (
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
      )}
    </div>
  );
}

export default function ApprovalsPage(): ReactNode {
  return (
    <Suspense fallback={<p className="muted">Loading…</p>}>
      <Queue />
    </Suspense>
  );
}
