"use client";
// Approval detail: the full decision card with every hashed field, the param diff, the countdown
// and (operator-only) Approve/Reject controls that echo the payload hash verbatim (TC-20.x).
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

  useEffect(() => {
    apiJson(ProfileList, "/profiles")
      .then((p) => setProfileNames(Object.fromEntries(p.items.map((x) => [x.id, x.display_name]))))
      .catch(() => undefined);
  }, []);

  useEffect(() => {
    apiJson(ApprovalView, `/approvals/${params.id}`)
      .then(setApproval)
      .catch((e: unknown) => {
        // a malformed/unreachable response must be visible, not a permanent "Loading approval…"
        if (e instanceof ApiFailure && e.status === 404) setNotFound(true);
        else setFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
      });
  }, [params.id]);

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
        <p role="alert" className="error-banner">
          <code className="chip">{failed}</code> The console could not load this approval.
        </p>
      </div>
    );
  }
  if (!approval) return <p className="muted">Loading approval…</p>;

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
