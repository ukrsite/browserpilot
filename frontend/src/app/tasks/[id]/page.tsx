"use client";
// Task detail (TC-2.x / TC-6.2 / TC-14.2): header facts, the inline approval card while the task
// waits, the step timeline, and 2-second polling (steps incremental by after_seq) that stops on
// terminal states and survives an api outage via the poll status indicator.
// ui-modernization S5: the first load uses the shared .skeleton (aria-busy, text-free — FR-73); a
// failed first load gets the FR-75 .error-state rail fingerprint, fix copy and a Retry control
// that bumps state through the existing fetch path (never a page reload). Polling failures change
// nothing here — the loaded surface stays visible (TC-11.2 boundary); 404 keeps its specific
// not-found treatment.
import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { apiJson, ApiFailure } from "@/lib/api";
import { ApprovalView, StepList, TaskView, type StepView, type TaskView as Task } from "@/lib/schemas";
import { StatusBadge } from "@/components/StatusBadge";
import { Fr48Code } from "@/components/Fr48Code";
import { FlagChip } from "@/components/FlagChip";
import { StepTimeline } from "@/components/StepTimeline";
import { ApprovalCard } from "@/components/ApprovalCard";
import { PollStatus } from "@/components/PollStatus";
import { Announcer } from "@/components/Announcer";
import { usePolling } from "@/lib/usePolling";
import { useSession } from "@/components/SessionProvider";
import { STATUS_TONE, TERMINAL, fmtDateTime } from "@/lib/format";

export default function TaskDetailPage(): ReactNode {
  const params = useParams<{ id: string }>();
  const id = params.id;
  const { session } = useSession();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";

  const [task, setTask] = useState<Task | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [steps, setSteps] = useState<StepView[]>([]);
  const [approval, setApproval] = useState<ApprovalView | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const lastSeq = useRef(0);
  const approvalFor = useRef<string | null>(null);

  const refresh = useCallback(async (): Promise<void> => {
    const t = await apiJson(TaskView, `/tasks/${id}`);
    setTask(t);
    setNotFound(false);
    setFailed(null);
    const sl = await apiJson(StepList, `/tasks/${id}/steps?after_seq=${lastSeq.current}&limit=200`);
    if (sl.items.length > 0) {
      lastSeq.current = sl.last_seq;
      setSteps((prev) => [...prev, ...sl.items]);
    }
    if (t.pending_approval_id) {
      if (approvalFor.current !== t.pending_approval_id) {
        approvalFor.current = t.pending_approval_id;
        apiJson(ApprovalView, `/approvals/${t.pending_approval_id}`)
          .then(setApproval)
          .catch(() => undefined);
      }
    } else {
      approvalFor.current = null;
      setApproval(null);
    }
  }, [id]);

  const handleError = useCallback((e: unknown): void => {
    // a malformed/unreachable response must be visible, never a permanent loading state
    if (e instanceof ApiFailure && e.status === 404) setNotFound(true);
    else setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
  }, []);

  useEffect(() => {
    lastSeq.current = 0;
    setSteps([]);
    void refresh().catch(handleError);
  }, [refresh, handleError]);

  function retry(): void {
    // FR-75: retry is a state bump through the existing fetch path — never location.reload()
    setFailed(null);
    void refresh().catch(handleError);
  }

  const tick = useCallback(async (): Promise<void> => {
    await refresh();
  }, [refresh]);
  const polling = usePolling(tick, { enabled: !!task && !TERMINAL.has(task.status) });

  async function cancel(): Promise<void> {
    try {
      const t = await apiJson(TaskView, `/tasks/${id}/cancel`, { method: "POST", body: {} });
      setTask(t);
      setNotice("Task cancelled.");
      void refresh().catch(() => undefined);
    } catch (e) {
      if (e instanceof ApiFailure && e.status === 409) {
        void refresh().catch(() => undefined);
      } else {
        setNotice("The cancellation could not be sent.");
      }
    }
  }

  if (notFound) {
    return (
      <div className="stack">
        <h1>Task not found</h1>
        <p>
          <Link href="/tasks">See all tasks</Link>
        </p>
      </div>
    );
  }
  if (!task && failed) {
    return (
      <div className="stack">
        <h1>Task</h1>
        <p role="alert" className="error-banner error-state">
          <code className="chip">{failed}</code> The console could not load this task — this is a
          load failure, not an empty step trail. Check that the API service is reachable, then
          retry.
        </p>
        <p>
          <button type="button" onClick={retry}>Retry</button>
        </p>
      </div>
    );
  }
  if (!task) {
    return (
      <div className="stack">
        <h1>Task</h1>
        <div className="skeleton" aria-busy="true" />
        <div className="skeleton" aria-busy="true" />
        <div className="skeleton" aria-busy="true" />
      </div>
    );
  }

  // the detail is one flat hairline card carrying the 3px state rail: coral for a failed/interrupted
  // task, otherwise the task status's own tone (the signature element is on every card)
  return (
    <div className={`stack card rail rail-${task.failure_reason ? "err" : STATUS_TONE[task.status]}`}>
      <h1 className="row">
        <StatusBadge status={task.status} />
        <span className="muted">Task {task.id.slice(0, 8)}</span>
      </h1>
      <p>{task.instruction}</p>
      <p className="muted">
        Profile: {task.target_profile} · created by {task.created_by.username} ·{" "}
        {fmtDateTime(task.created_at)}
        {task.queue_position !== null ? (
          <>
            {" · "}
            <span data-testid="queue-pos">#{task.queue_position}</span>
          </>
        ) : null}
      </p>
      <p className="row">
        {task.needs_operator_review ? <FlagChip flag="review" /> : null}
        {task.verification_overdue ? <FlagChip flag="overdue" /> : null}
        {task.partially_completed ? <FlagChip flag="partial" /> : null}
      </p>
      {task.needs_review_reason ? <p className="notice">{task.needs_review_reason}</p> : null}
      {task.failure_reason ? (
        <p className="row">
          <span className="muted">FR-48 failure reason:</span>
          <Fr48Code code={task.failure_reason} detail={task.failure_detail} />
        </p>
      ) : null}
      {task.finish?.summary ? <p className="muted">{task.finish.summary}</p> : null}
      {task.created_records.length > 0 ? (
        <div>
          <p className="label">Records created</p>
          <ul data-testid="created-records">
            {task.created_records.map((r, i) => (
              <li key={`${r.kind}-${r.id}-${i}`}>
                {r.kind} {r.id}
              </li>
            ))}
          </ul>
        </div>
      ) : null}

      {task.status === "VERIFYING" ? (
        <p className="notice">
          Verification pending — the independent verifier is checking the records this task touched.{" "}
          <Link href={`/tasks/${id}/verification`}>Open verification report</Link>
        </p>
      ) : null}
      {TERMINAL.has(task.status) && task.verification.available ? (
        <p>
          <Link href={`/tasks/${id}/verification`}>Open verification report</Link>
        </p>
      ) : null}

      {task.pending_approval_id && approval ? (
        <>
          <p className="notice">A sensitive action requires approval before the task can continue.</p>
          <ApprovalCard
            approval={approval}
            isOperator={isOperator}
            onDecided={(_a, t) => setTask(t)}
            showTaskLink={false}
          />
        </>
      ) : null}

      <Announcer message={notice} />
      <PollStatus state={polling} />

      {isOperator && !TERMINAL.has(task.status) ? (
        <p>
          <button type="button" onClick={() => void cancel()}>
            Cancel task
          </button>
        </p>
      ) : null}

      <h2>Steps</h2>
      <StepTimeline steps={steps} />
    </div>
  );
}
