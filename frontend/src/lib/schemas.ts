// Zod schemas for every API payload the console renders (API contracts §3-§6 as implemented by
// backend/src/browserpilot/api/routers/*). `.passthrough()` everywhere: additive server fields are
// never a client break; the fields we DO render are validated exactly.
import { z } from "zod";

export const TaskStatus = z.enum([
  "PENDING", "RUNNING", "AWAITING_APPROVAL", "VERIFYING", "SUCCEEDED", "FAILED", "CANCELLED",
]);
export type TaskStatus = z.infer<typeof TaskStatus>;

export const UserProfile = z.object({
  id: z.string(),
  username: z.string(),
  role: z.enum(["operator", "auditor", "admin"]),
});

export const SessionView = z.object({
  user: UserProfile,
  csrf_token: z.string(),
  session_expires_at: z.string().nullable(),
  idle_expires_at: z.string().nullable(),
});
export type SessionView = z.infer<typeof SessionView>;

export const TaskView = z
  .object({
    id: z.string(),
    instruction: z.string(),
    target_profile: z.string(),
    status: TaskStatus,
    failure_reason: z.string().nullable(),
    failure_detail: z.string().nullable(),
    params: z.unknown(),
    customer_lookup: z.unknown(),
    limits: z.unknown(),
    created_by: z.object({ id: z.string(), username: z.string() }),
    created_at: z.string().nullable(),
    started_at: z.string().nullable(),
    finished_at: z.string().nullable(),
    queue_position: z.number().int().nullable(),
    step_count: z.number().int(),
    approval_wait_seconds: z.number().int().nullable(),
    pending_approval_id: z.string().nullable(),
    needs_operator_review: z.boolean(),
    needs_review_reason: z.string().nullable(),
    verification_overdue: z.boolean(),
    partially_completed: z.boolean(),
    // contract shape (api_contracts §created_records): {"kind","id","step_id","created_at"}
    created_records: z.array(
      z.object({ kind: z.string(), id: z.string(), step_id: z.string().optional(), created_at: z.string().optional() }),
    ),
    // list payloads omit params/limits/metrics/finish entirely (api/routers/tasks.py pops them),
    // so every field the list drops must tolerate absence as well as null
    finish: z.object({ outcome: z.string(), summary: z.string().nullable() }).nullable().optional(),
    metrics: z.unknown(),
    verification: z.object({ available: z.boolean(), overall: z.string().nullable() }),
  })
  .passthrough();
export type TaskView = z.infer<typeof TaskView>;

export const TaskList = z.object({
  items: z.array(TaskView.passthrough()),
  next_cursor: z.string().nullable(),
});
export type TaskList = z.infer<typeof TaskList>;

export const StepView = z
  .object({
    id: z.string(),
    task_id: z.string(),
    seq: z.number().int(),
    action_type: z.string(),
    action: z.unknown(),
    rationale: z.string().nullable(),
    validation: z.object({ result: z.string(), errors: z.array(z.unknown()) }),
    policy_class: z.string().nullable(),
    state: z.string(),
    approval: z
      .object({ id: z.string(), status: z.string(), payload_hash: z.string().nullable() })
      .nullable(),
    execution: z.object({ result: z.unknown(), resolved_target: z.unknown() }).nullable(),
    snapshot_id: z.string().nullable(),
    snapshot_sha256: z.string().nullable(),
    created_at: z.string().nullable(),
    started_at: z.string().nullable(),
    finished_at: z.string().nullable(),
  })
  .passthrough();
export type StepView = z.infer<typeof StepView>;

export const StepList = z.object({ items: z.array(StepView), last_seq: z.number().int() });
export type StepList = z.infer<typeof StepList>;

export const ApprovalField = z
  .object({
    name: z.string(),
    label: z.string().nullable().optional(),
    type: z.string().nullable().optional(),
    value: z.union([z.string(), z.null()]).optional(),
    present: z.boolean().optional(),
    hidden: z.boolean().optional(),
  })
  .passthrough();

export type ApprovalField = z.infer<typeof ApprovalField>;

export const ParamCheck = z
  .object({
    field: z.string(),
    param: z.string(),
    expected: z.unknown(),
    observed: z.unknown(),
    matches: z.boolean(),
  })
  .passthrough();

export const ApprovalStatus = z.enum([
  "pending", "approved", "rejected", "expired", "cancelled", "superseded",
]);

export const ApprovalView = z
  .object({
    id: z.string(),
    task_id: z.string(),
    step_id: z.string().nullable(),
    task_instruction_excerpt: z.string().nullable(),
    kind: z.string(),
    status: ApprovalStatus,
    summary: z.string().nullable(),
    payload: z
      .object({ fields: z.array(ApprovalField).optional(), action: z.unknown().optional() })
      .passthrough(),
    payload_hash: z.string().nullable(),
    param_checks: z.array(ParamCheck),
    requested_at: z.string().nullable(),
    expires_at: z.string().nullable(),
    seconds_remaining: z.number().int().nullable(),
    decided_by: z.object({ id: z.string(), username: z.string() }).nullable(),
    decided_at: z.string().nullable(),
    decision_reason: z.string().nullable(),
    consumed: z.boolean(),
  })
  .passthrough();
export type ApprovalView = z.infer<typeof ApprovalView>;

export const ApprovalList = z.object({
  items: z.array(ApprovalView),
  next_cursor: z.string().nullable(),
});
export type ApprovalList = z.infer<typeof ApprovalList>;

export const AuditEvent = z
  .object({
    id: z.number().int(),
    chain_id: z.string().nullable(),
    task_id: z.string().nullable(),
    step_id: z.string().nullable(),
    seq: z.number().int(),
    actor: z.string(),
    actor_user: z.object({ id: z.string(), username: z.string() }).nullable(),
    event_type: z.string(),
    payload: z.record(z.unknown()),
    prev_hash: z.string(),
    hash: z.string(),
    created_at: z.string(),
  })
  .passthrough();
export type AuditEvent = z.infer<typeof AuditEvent>;

export const AuditList = z.object({
  items: z.array(AuditEvent),
  next_cursor: z.string().nullable(),
});
export type AuditList = z.infer<typeof AuditList>;

export const VerifyAttempt = z
  .object({ at: z.string().nullable(), outcome: z.string(), detail: z.string().nullable() })
  .passthrough();

export const VerifyCheck = z
  .object({
    record: z.string().nullable(),
    check: z.string(),
    status: z.string(),
    expected: z.union([z.string(), z.number(), z.null()]).optional(),
    actual: z.union([z.string(), z.number(), z.null()]).optional(),
    attempts: z.array(VerifyAttempt),
  })
  .passthrough();

export const VerificationReport = z
  .object({
    task_id: z.string(),
    // verification_reports.scope is a TEXT column (customer|job|invoice, migration 0002 l.65), so the
    // API echoes a bare string here; keep the record form too in case a richer scope ever lands.
    scope: z.union([z.record(z.unknown()), z.string()]),
    overall: z.enum(["pass", "fail"]),
    safety_violation: z.boolean(),
    verifier_identity: z.string(),
    started_at: z.string().nullable(),
    completed_at: z.string().nullable(),
    checks: z.array(VerifyCheck),
  })
  .passthrough();
export type VerificationReport = z.infer<typeof VerificationReport>;

export const ProfileList = z.object({
  items: z.array(
    z
      .object({
        id: z.string(),
        display_name: z.string(),
        origin: z.string(),
        default_currency: z.string(),
      })
      .passthrough(),
  ),
});
export type ProfileItem = z.infer<typeof ProfileList>["items"][number];
