"use client";
// Approval detail: the full decision card with every hashed field, the param diff, the countdown
// and (operator-only) Approve/Reject controls that echo the payload hash verbatim (TC-20.x).
// ui-modernization S4: the first-fetch window shows the shimmer skeleton carrying the asserted
// literal "Loading approval…" inside it (FR-73/FR-78, condition 5 — the string's only
// assertion lives in this slice's spec); a failed fetch shows the error fingerprint (FR-75) with
// fix copy and a retry — a state bump that re-runs the existing fetch effect (no polling here,
// never location.reload()); the retry control exists ONLY in the failed branch.
import { useEffect, useState, type ReactNode } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { apiJson, ApiFailure } from "@/lib/api";
import { ApprovalView, ProfileList } from "@/lib/schemas";
import { ApprovalCard } from "@/components/ApprovalCard";
import { useSession } from "@/components/SessionProvider";

export default function ApprovalDetailPage(): ReactNode {
  const params = useParams<{ id: string }>();
  const { session } = useSession();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";
  const [approval, setApproval] = useState<ApprovalView | null>(null);
  const [notFound, setNotFound] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const [profileNames, setProfileNames] = useState<Record<string, string>>({});
  // retry = state bump that re-runs the approval fetch effect below (no polling on this page)
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    apiJson(ProfileList, "/profiles")
      .then((p) => setProfileNames(Object.fromEntries(p.items.map((x) => [x.id, x.display_name]))))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    apiJson(ApprovalView, `/approvals/${params.id}`)
      .then((a) => {
        setApproval(a);
        setFailed(null);
      })
      .catch((e: unknown) => {
        // a malformed/unreachable response must be visible, not a permanent "Loading approval…"
        if (e instanceof ApiFailure && e.status === 404) setNotFound(true);
        else setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
      });
  }, [params.id, nonce]);

  function retry(): void {
    setFailed(null);
    setNonce((n) => n + 1);
  }

  if (notFound) {
    return (
      <div className="stack">
        <h1>Approval not found</h1>
        <p>
          <Link href="/approvals">Back to the approval queue</Link>
        </p>
      </div>
    );
  }
  if (!approval && failed) {
    return (
      <div className="stack">
        <h1>Approval</h1>
        <p role="alert" className="error-banner error-state">
          <code className="chip">{failed}</code> The console could not load this approval. Check that
          the API is reachable, then retry — the queue stays available meanwhile.
        </p>
        <p className="row">
          <button type="button" onClick={retry}>
            Retry
          </button>{" "}
          <Link href="/approvals">Back to the approval queue</Link>
        </p>
      </div>
    );
  }
  if (!approval)
    return (
      <div className="stack">
        <div className="skeleton" aria-busy="true">
          <p className="muted">Loading approval…</p>
        </div>
      </div>
    );

  return (
    <div className="stack">
      <h1>Approval</h1>
      <ApprovalCard
        approval={approval}
        isOperator={isOperator}
        profileNames={profileNames}
        onDecided={(a, t) => {
          setApproval(a);
          void t;
        }}
        showTaskLink
      />
    </div>
  );
}
