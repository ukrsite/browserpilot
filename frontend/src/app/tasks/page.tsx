"use client";
// Task list (TC-19.x): every state with badges, the FR-48 reason code, queue position and the
// flags. The table refreshes on the polling interval while anything is non-terminal.
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { ApiFailure, apiJson } from "@/lib/api";
import { TaskList, type TaskView } from "@/lib/schemas";
import { StatusBadge } from "@/components/StatusBadge";
import { Fr48Code } from "@/components/Fr48Code";
import { FlagChip } from "@/components/FlagChip";
import { PollStatus } from "@/components/PollStatus";
import { usePolling } from "@/lib/usePolling";
import { STATUS_TONE, TERMINAL, fmtDateTime } from "@/lib/format";

export default function TasksPage(): ReactNode {
  const [tasks, setTasks] = useState<TaskView[] | null>(null);
  const [failed, setFailed] = useState<string | null>(null);
  // retry bump: changing nonce re-runs the load effect (same pattern as the approvals page)
  const [nonce, setNonce] = useState(0);

  const load = async (): Promise<void> => {
    const list = await apiJson(TaskList, "/tasks");
    setTasks(list.items);
    setFailed(null);
  };
  useEffect(() => {
    // surface the real failure code — an unusable response (schema, 4xx) must not masquerade as a dead API
    void load().catch((e: unknown) => setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID"));
  }, [nonce]); // nonce is the retry bump; load is stateless (same pattern as the approvals page)
  const anyActive = (tasks ?? []).some((t) => !TERMINAL.has(t.status));
  const polling = usePolling(load, { enabled: anyActive });

  function retry(): void {
    setNonce((n) => n + 1);
  }

  if (failed) {
    return (
      <div className="stack">
        <h1>Tasks</h1>
        <p role="alert" className="error-banner error-state">
          <code className="chip">{failed}</code> The console could not load the task list — this is
          not an empty queue. Check that the API is reachable, then retry.
        </p>
        <p className="row">
          <button type="button" onClick={retry}>
            Retry
          </button>
        </p>
      </div>
    );
  }

  return (
    <div className="stack">
      <a className="skip-link" href="#task-list">
        Skip to task list
      </a>
      <h1>Tasks</h1>
      <PollStatus state={polling} />
      {!tasks ? (
        <div className="skeleton skeleton-list" aria-busy="true" />
      ) : (
        <div className="table-scroll">
        <table className="grid" id="task-list">
          <caption className="muted label">Task list</caption>
          <thead>
            <tr>
              <th>Created</th>
              <th>Instruction</th>
              <th>Status</th>
              <th>Queue</th>
              <th>Failure</th>
              <th>Flags</th>
              <th>Approval</th>
            </tr>
          </thead>
          <tbody>
            {tasks.map((t) => (
              <tr key={t.id} className={`rail rail-${STATUS_TONE[t.status]}`}>
                <td className="mono nowrap">{fmtDateTime(t.created_at)}</td>
                <td className="prose">
                  <Link href={`/tasks/${t.id}`}>{t.instruction}</Link>
                </td>
                <td>
                  <StatusBadge status={t.status} />
                </td>
                <td>{t.queue_position !== null ? <span data-testid="queue-pos">#{t.queue_position}</span> : <span className="muted">—</span>}</td>
                <td>{t.failure_reason ? <Fr48Code code={t.failure_reason} detail={t.failure_detail} /> : <span className="muted">—</span>}</td>
                <td>
                  {t.needs_operator_review ? <FlagChip flag="review" /> : null}
                  {t.verification_overdue ? <FlagChip flag="overdue" /> : null}
                  {t.partially_completed ? <FlagChip flag="partial" /> : null}
                  {!t.needs_operator_review && !t.verification_overdue && !t.partially_completed ? (
                    <span className="muted">—</span>
                  ) : null}
                </td>
                <td>
                  {t.pending_approval_id ? (
                    <Link href={`/approvals/${t.pending_approval_id}`}>Review approval</Link>
                  ) : (
                    <span className="muted">—</span>
                  )}
                </td>
              </tr>
            ))}
            {tasks.length === 0 ? (
              <tr>
                <td colSpan={7} className="muted">
                  <div className="empty-state">No tasks yet.</div>
                </td>
              </tr>
            ) : null}
          </tbody>
        </table>
        </div>
      )}
    </div>
  );
}
