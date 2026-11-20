"use client";
// The approval decision surface (TC-20.x): renders every hashed field, the exact payload_hash, the
// param diff, a live countdown, and — for operators only — Approve/Reject buttons that echo the
// displayed hash verbatim. A synchronous ref guard makes double-fire structurally impossible
// (TC-20.6); expired/cancelled cards drop the controls entirely (TC-20.5, auditor zero-control).
import { useEffect, useRef, useState, type ReactNode } from "react";
import { z } from "zod";
import { apiJson, ApiFailure } from "@/lib/api";
import { ApprovalView, TaskView, type TaskStatus } from "@/lib/schemas";
import { APPROVAL_TONE, expiresLabel, scalarText } from "@/lib/format";
import { HashDisplay, shortHash } from "./HashDisplay";
import { ValueCell } from "./ValueCell";
import { ApprovalBadge } from "./StatusBadge";
import { Announcer } from "./Announcer";

const DecisionResponse = z.object({ approval: ApprovalView, task: TaskView });

export interface ApprovalCardProps {
  approval: ApprovalView;
  isOperator: boolean;
  taskStatus?: TaskStatus;
  profileNames?: Record<string, string>;
  onDecided?: (approval: ApprovalView, task: TaskView) => void;
  showTaskLink?: boolean;
}

export function ApprovalCard({
  approval: initial,
  isOperator,
  profileNames,
  onDecided,
  showTaskLink = false,
}: ApprovalCardProps): ReactNode {
  const [approval, setApproval] = useState(initial);
  const [pending, setPending] = useState(false);
  const [gone, setGone] = useState(false); // server said expired: controls disappear
  const [error, setError] = useState<{ code: string; message: string } | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const busy = useRef(false);
  const idRef = useRef(approval.id);
  if (idRef.current !== approval.id) {
    idRef.current = approval.id;
    setApproval(initial);
    setGone(false);
    setError(null);
  }

  // countdown from the server-provided remainder, re-fetched once it reaches zero
  const [seconds, setSeconds] = useState<number | null>(approval.seconds_remaining);
  useEffect(() => {
    setSeconds(approval.seconds_remaining);
  }, [approval.id, approval.seconds_remaining]);
  useEffect(() => {
    if (approval.status !== "pending") return;
    const t = setInterval(() => setSeconds((s) => (s === null ? null : Math.max(0, s - 1))), 1000);
    return () => clearInterval(t);
  }, [approval.status]);

  useEffect(() => {
    if (approval.status === "pending" && seconds === 0) {
      apiJson(ApprovalView, `/approvals/${approval.id}`)
        .then((fresh) => {
          setApproval(fresh);
          setSeconds(fresh.seconds_remaining);
          if (fresh.status !== "pending") setGone(true);
        })
        .catch(() => undefined);
    }
  }, [approval.status, seconds, approval.id]);

  const isPending = approval.status === "pending";
  const controls = isOperator && (isPending || approval.status === "approved" || approval.status === "rejected") && !gone;

  async function decide(decision: "approve" | "reject"): Promise<void> {
    if (busy.current || !isPending) return;
    busy.current = true;
    setPending(true);
    setError(null);
    try {
      const res = await apiJson(DecisionResponse, `/approvals/${approval.id}/decision`, {
        method: "POST",
        body: { decision, payload_hash: approval.payload_hash },
      });
      setApproval(res.approval);
      setNotice(
        decision === "approve" ? "Approved — the task resumed." : "Rejected — the task was cancelled.",
      );
      onDecided?.(res.approval, res.task);
    } catch (e) {
      if (e instanceof ApiFailure) {
        setError({ code: e.code, message: e.message });
        if (e.code === "APPROVAL_EXPIRED") setGone(true);
        else {
          // any other refusal: ask the server what actually happened (best effort)
          apiJson(ApprovalView, `/approvals/${approval.id}`)
            .then((fresh) => {
              setApproval(fresh);
              if (fresh.status !== "pending") setGone(true);
            })
            .catch(() => undefined);
        }
      } else {
        setError({ code: "DECISION_FAILED", message: "The decision could not be sent." });
      }
    } finally {
      busy.current = false;
      setPending(false);
    }
  }

  const fields = approval.payload.fields ?? [];
  const profileId = (approval.payload as { profile?: { id?: string } }).profile?.id;
  const hash = approval.payload_hash ?? "";

  return (
    <section className={`card rail rail-${APPROVAL_TONE[approval.status] ?? "neutral"}`}>
      {approval.summary ? <p>{approval.summary}</p> : null}
      {approval.task_instruction_excerpt ? <p className="muted">{approval.task_instruction_excerpt}</p> : null}
      <p className="row">
        <ApprovalBadge status={approval.status} />
        {profileId ? <span className="muted">Profile: {profileNames?.[profileId] ?? profileId}</span> : null}
        {showTaskLink ? (
          <a href={`/tasks/${approval.task_id}`}>open task</a>
        ) : null}
      </p>
      <HashDisplay hash={hash} />
      {isPending && seconds !== null ? (
        <p>
          <span data-testid="countdown" className="countdown">
            {expiresLabel(seconds)}
          </span>
        </p>
      ) : null}

      {/* tabIndex makes the capped-height wrapper a keyboard-reachable scroll region —
          axe scrollable-region-focusable (same fix as the approvals/audit/verification tables;
          the task list needs none — its row links already make the region reachable) */}
      <div className="table-scroll" tabIndex={0}>
      <table className="grid fields-table">
        <thead>
          <tr>
            <th>Field</th>
            <th>Value</th>
          </tr>
        </thead>
        <tbody>
          {fields.map((f, i) => (
            <tr key={`${f.name}-${i}`}>
              <td className="muted">{f.label ?? f.name}</td>
              <ValueCell field={f} />
            </tr>
          ))}
        </tbody>
      </table>
      </div>

      {approval.param_checks.length > 0 ? (
        /* Same scroll-region treatment as the fields table above: at 375px a four-column diff
           must scroll inside the region, not squeeze into shredded wraps (Gate 8 round-2 f1). */
        <div className="table-scroll" tabIndex={0}>
        <table className="grid">
          <thead>
            <tr>
              <th>Field</th>
              <th>Param</th>
              <th>Expected</th>
              <th>Observed</th>
            </tr>
          </thead>
          <tbody>
            {approval.param_checks.map((c, i) => (
              <tr key={i} className={c.matches ? "param-check" : "param-check mismatch"}>
                <td>{c.field}</td>
                <td><code className="mono">{c.param}</code></td>
                <td>{scalarText(c.expected)}</td>
                <td>{scalarText(c.observed)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      ) : null}

      {approval.decided_by ? (
        <p className="muted">
          Decided by {approval.decided_by.username}
          {approval.decision_reason ? ` — ${approval.decision_reason}` : ""}
        </p>
      ) : null}

      {approval.status === "expired" ? (
        <p>approval expired before a decision was recorded.</p>
      ) : null}
      {approval.status === "cancelled" ? (
        <p>
          {approval.kind === "agent_requested"
            ? "The agent requested a pause — this approval was cancelled."
            : "This approval was cancelled with its task."}
        </p>
      ) : null}
      {approval.status === "superseded" ? <p>This approval was replaced by a newer request.</p> : null}

      {error ? (
        <div role="alert" className="error-banner error-state">
          <code className="chip">{error.code}</code>
          <span>{error.message}</span>
        </div>
      ) : null}
      <Announcer message={notice} />

      {controls ? (
        <p className="row">
          <button type="button" className="decision-approve" disabled={pending || !isPending} onClick={() => void decide("approve")}>
            Approve&nbsp;{shortHash(hash)}
          </button>
          <button type="button" className="decision-reject" disabled={pending || !isPending} onClick={() => void decide("reject")}>
            Reject&nbsp;{shortHash(hash)}
          </button>
        </p>
      ) : null}
    </section>
  );
}
