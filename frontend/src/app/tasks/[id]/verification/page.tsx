"use client";
// Verification report view (TC-22.4/22.8): answers every task state — a real report for terminal
// tasks, a pending panel while VERIFYING, and a plain "no report yet" line for tasks that never
// reached verification. A 404 (no report on a terminal task) degrades to the same line.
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
  }, [params.id]);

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
  if (state === "loading" && !failed) return <p className="muted">Loading verification report…</p>;

  return (
    <div className="stack">
      <h1 className="row">
        Verification report {task ? <StatusBadge status={task.status} /> : null}
      </h1>
      <p>
        <Link href={`/tasks/${params.id}`}>Back to task</Link>
      </p>
      {failed ? (
        <p role="alert" className="error-banner">
          <code className="chip">{failed}</code> The console could not load the verification
          report — the verdict is unknown, not absent.
        </p>
      ) : null}
      {state === "ready" && report ? <VerificationReportView report={report} /> : null}
      {state === "pending" ? (
        <p data-testid="report-verdict" className="notice">
          Verification pending — the verifier has not completed its checks yet.
        </p>
      ) : null}
      {state === "none" ? <p className="muted">No verification report yet.</p> : null}
    </div>
  );
}
