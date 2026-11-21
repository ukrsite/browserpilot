"use client";
// Verification report view (TC-22.4/22.8): answers every task state — a real report for terminal
// tasks, a pending panel while VERIFYING, and a plain "no report yet" line for tasks that never
// reached verification. A 404 (no report on a terminal task) degrades to the same line.
// ui-modernization S5: the load window uses the shared .skeleton (FR-73) and a failed load gets
// the FR-75 .error-state rail fingerprint with a Retry control (a state bump re-running this
// effect's fetch path — never a page reload); the copy keeps the failure/absent distinction the
// contract requires. The pending and not-found states keep their existing specific treatments.
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { apiJson, ApiFailure } from "@/lib/api";
import { TaskView, VerificationReport, type TaskView as Task } from "@/lib/schemas";
import { VerificationReportView } from "@/components/VerificationReportView";
import { StatusBadge } from "@/components/StatusBadge";
import { TERMINAL } from "@/lib/format";

export default function VerificationPage(): ReactNode {
  const params = useParams<{ id: string }>();
  const [task, setTask] = useState<Task | null>(null);
  const [report, setReport] = useState<VerificationReport | null>(null);
  const [state, setState] = useState<"loading" | "ready" | "pending" | "none">("loading");
  const [taskMissing, setTaskMissing] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    let active = true;
    const run = async (): Promise<void> => {
      let t: Task;
      try {
        t = await apiJson(TaskView, `/tasks/${params.id}`);
      } catch (e) {
        if (!active) return;
        // Gate 8: a failed load must end in a named state — never the permanent "Loading…" lie,
        // and never the "no report yet" line, which would read as a fact about verification.
        if (e instanceof ApiFailure && e.status === 404) setTaskMissing(true);
        else setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
        return;
      }
      if (!active) return;
      setTask(t);
      if (!TERMINAL.has(t.status) && t.status !== "VERIFYING") {
        setState("none");
        return;
      }
      try {
        const r = await apiJson(VerificationReport, `/tasks/${params.id}/verification`);
        if (!active) return;
        setReport(r);
        setState("ready");
      } catch (e) {
        if (!active) return;
        if (e instanceof ApiFailure && e.code === "VERIFICATION_PENDING") setState("pending");
        else if (e instanceof ApiFailure && e.status === 404) setState("none");
        else setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
      }
    };
    void run();
    return () => {
      active = false;
    };
  }, [params.id, attempt]);

  function retry(): void {
    // FR-75: retry bumps the fetch state and re-runs the existing effect path — no reload
    setFailed(null);
    setState("loading");
    setAttempt((a) => a + 1);
  }

  if (taskMissing) {
    return (
      <div className="stack">
        <h1>Task not found</h1>
        <p>
          <Link href="/tasks">See all tasks</Link>
        </p>
      </div>
    );
  }
  if (state === "loading" && !failed) {
    return (
      <div className="stack">
        <h1 className="row">
          Verification report {task ? <StatusBadge status={task.status} /> : null}
        </h1>
        <div className="skeleton" aria-busy="true" />
        <div className="skeleton" aria-busy="true" />
      </div>
    );
  }

  return (
    <div className="stack">
      <h1 className="row">
        Verification report {task ? <StatusBadge status={task.status} /> : null}
      </h1>
      <p>
        <Link href={`/tasks/${params.id}`}>Back to task</Link>
      </p>
      {failed ? (
        <>
          <p role="alert" className="error-banner error-state">
            <code className="chip">{failed}</code> The console could not load the verification
            report — the verdict is unknown, not absent. Check that the API service is reachable,
            then retry.
          </p>
          <p>
            <button type="button" onClick={retry}>Retry</button>
          </p>
        </>
      ) : null}
      {state === "ready" && report ? <VerificationReportView report={report} /> : null}
      {state === "pending" ? (
        <p data-testid="report-verdict" className="notice pending-panel">
          Verification pending — the verifier has not completed its checks yet.
        </p>
      ) : null}
      {state === "none" ? <p className="muted empty-state">No verification report yet.</p> : null}
    </div>
  );
}
