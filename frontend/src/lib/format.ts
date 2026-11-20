// Presentation helpers: status vocabulary, timestamps, countdowns, whitespace markers.
import { createElement, type ReactNode } from "react";
import type { TaskStatus } from "./schemas";

export const TERMINAL: ReadonlySet<TaskStatus> = new Set(["SUCCEEDED", "FAILED", "CANCELLED"]);

export const STATUS_LABEL: Record<TaskStatus, string> = {
  PENDING: "Pending",
  RUNNING: "Running",
  AWAITING_APPROVAL: "Awaiting approval",
  VERIFYING: "Verifying",
  SUCCEEDED: "Succeeded",
  FAILED: "Failed",
  CANCELLED: "Cancelled",
};

export type Tone = "ok" | "warn" | "err" | "info" | "neutral" | "proposed";
// mistral-redesign S1: a newly proposed task reads violet (--state-proposed) — the model's draft
// — and a running/verifying one azure; approval "approved" moves to azure too (ok/teal is
// reserved for database-verified, the product's load-bearing distinction).
export const STATUS_TONE: Record<TaskStatus, Tone> = {
  PENDING: "proposed",
  RUNNING: "info",
  AWAITING_APPROVAL: "warn",
  VERIFYING: "info",
  SUCCEEDED: "ok",
  FAILED: "err",
  CANCELLED: "neutral",
};

/** Approval-state → tone, single source for badge and card rail (design.md status rail). */
export const APPROVAL_TONE: Record<string, Tone> = {
  approved: "info",
  rejected: "err",
  expired: "neutral",
  cancelled: "neutral",
  pending: "warn",
};

export const APPROVAL_STATUS_LABEL: Record<string, string> = {
  pending: "Pending",
  approved: "Approved",
  rejected: "Rejected",
  expired: "Expired",
  cancelled: "Cancelled",
  superseded: "Superseded",
};

export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

/** Countdown copy: "expires in 12m 30s" (never below zero; zero → "expired"). */
export function expiresLabel(totalSeconds: number): string {
  if (totalSeconds <= 0) return "expired";
  const m = Math.floor(totalSeconds / 60);
  const s = totalSeconds % 60;
  return `expires in ${m}m ${s}s`;
}

/** Verification attempt outcomes arrive snake_cased; operators read them as words. */
export function outcomeLabel(outcome: string): string {
  return outcome.replaceAll("_", " ");
}

// char (as escape) → visible marker
const MARKED: Record<string, string> = {
  " ": "·", // ordinary space
  "\t": "⇥", // tab
  "\n": "↵", // newline
  "\r": "↵",
  " ": "⍽", // NBSP
  " ": "◻", // en space
  " ": "◻", // em space
  " ": "◻", // thin space
  " ": "◻", // hair space
};

function isWhitespaceChar(ch: string): boolean {
  return ch in MARKED;
}

/** Markers appear only where whitespace is consequential: any non-ASCII whitespace/control
 *  character, leading or trailing whitespace, or doubled spaces. Normal prose is untouched. */
export function hasWhitespaceAnomaly(value: string): boolean {
  for (const ch of value) {
    if (isWhitespaceChar(ch) && ch !== " ") return true; // nbsp / tab / other exotic space
    if (/[^\x20-\x7e]/.test(ch) && !isWhitespaceChar(ch)) return true; // non-printable control
  }
  return /^\s/.test(value) || /\s$/.test(value) || /\s\s/.test(value);
}

/** Render a string with visible-whitespace markers when its spaces are load-bearing (TC-22.7). */
export function withWhitespaceMarkers(value: string): ReactNode {
  if (!hasWhitespaceAnomaly(value)) return value;
  const parts: ReactNode[] = [];
  let buf = "";
  const flush = () => {
    if (buf) parts.push(buf);
    buf = "";
  };
  for (const ch of value) {
    const marker = MARKED[ch];
    if (marker === undefined) {
      buf += ch;
      continue;
    }
    flush();
    parts.push(
      createElement(
        "span",
        { key: parts.length, className: "ws-marker", role: "img", "aria-label": "whitespace" },
        marker,
      ),
    );
  }
  flush();
  return parts;
}

/** Display any scalar from a payload/check value: null → em dash, else String(). */
export function scalarText(v: unknown): string {
  if (v === null || v === undefined) return "—";
  return String(v);
}
