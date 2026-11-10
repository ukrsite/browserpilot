"use client";
// Rendering of one hashed approval field: plain values verbatim, [secret:<ref>] indirections as
// chips (the literal never reaches the DOM, TC-6.25), hidden fields by presence only, and long
// values collapsed behind an expander (TC-20.11 / TC-20.12 / TC-20.13).
import { useId, useState, type ReactNode } from "react";
import { SecretChip } from "./SecretChip";
import type { ApprovalField } from "@/lib/schemas";

const SECRET_RE = /^\[secret:([A-Za-z0-9_.-]+)\]$/;
const COLLAPSE_AT = 160;

export function ValueCell({ field }: { field: ApprovalField }): ReactNode {
  const labelId = useId();
  const name = <code className="mono muted">{field.name}</code>;
  let value: ReactNode;
  if (typeof field.value === "string" && SECRET_RE.test(field.value)) {
    // a `[secret:<ref>]` placeholder is safe to reveal even on a hidden field — the ref name is not
    // the credential; checking hidden first (as earlier revisions did) swallowed the chip (TC-20.11)
    const refName = field.value.match(SECRET_RE)?.[1] ?? "";
    value = <SecretChip refName={refName} />;
  } else if (field.hidden || field.present) {
    value = <span>present — value withheld (hidden field)</span>;
  } else if (typeof field.value === "string" && field.value.length > COLLAPSE_AT) {
    value = <LongValue value={field.value} />;
  } else if (field.value === null || field.value === undefined) {
    value = <span className="muted">—</span>;
  } else {
    value = <span>{String(field.value)}</span>;
  }
  return (
    <td aria-labelledby={labelId}>
      <span className="row" id={labelId} hidden>
        {field.label ?? field.name}
      </span>
      {name}
      {value}
    </td>
  );
}

function LongValue({ value }: { value: string }): ReactNode {
  const [open, setOpen] = useState(false);
  return (
    <span>
      {open ? value : `${value.slice(0, COLLAPSE_AT)}…`}
      {open ? (
        <button type="button" aria-expanded="true" onClick={() => setOpen(false)}>
          Hide
        </button>
      ) : (
        <button type="button" aria-expanded="false" onClick={() => setOpen(true)}>
          Show full value
        </button>
      )}
    </span>
  );
}
