import type { ReactNode } from "react";

// Task-level flags (TC-2.5): needs_operator_review, verification_overdue, partially_completed.
export function FlagChip({ flag }: { flag: "review" | "overdue" | "partial" }): ReactNode {
  const text =
    flag === "review" ? "Needs operator review" : flag === "overdue" ? "Verification overdue" : "Partially completed";
  const tone = flag === "overdue" ? "warn" : "err";
  return <span className={`chip badge-${tone}`}>{text}</span>;
}
