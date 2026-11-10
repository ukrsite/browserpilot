import { APPROVAL_TONE, STATUS_LABEL, STATUS_TONE, type Tone } from "@/lib/format";
import type { ReactNode } from "react";
import type { TaskStatus } from "@/lib/schemas";

export function StatusBadge({ status }: { status: TaskStatus }): ReactNode {
  return <span className={`badge badge-${STATUS_TONE[status]}`}>{STATUS_LABEL[status]}</span>;
}

export function ApprovalBadge({ status, tone }: { status: string; tone?: Tone }): ReactNode {
  return <span className={`badge badge-${tone ?? APPROVAL_TONE[status] ?? "neutral"}`}>{label(status)}</span>;
}

function label(status: string): string {
  return status.charAt(0).toUpperCase() + status.slice(1);
}
