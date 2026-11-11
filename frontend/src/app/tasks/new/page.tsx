"use client";
// Task submission (TC-15.6): client-side refuse-before-network for an empty request, one stable
// Idempotency-Key per rendered form, and a synchronous guard so a double-click submits once.
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useRouter } from "next/navigation";
import { apiJson, ApiFailure } from "@/lib/api";
import { ProfileList, TaskView, type ProfileItem } from "@/lib/schemas";
import { useIdempotencyKey } from "@/lib/idempotency";
import { useSession } from "@/components/SessionProvider";

export default function NewTaskPage(): ReactNode {
  const router = useRouter();
  const { session, loading } = useSession();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";
  const key = useIdempotencyKey();
  const [profiles, setProfiles] = useState<ProfileItem[]>([]);
  const [profilesFailed, setProfilesFailed] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);

  useEffect(() => {
    // a profile-list outage must not masquerade as "no profiles exist" (Gate 8 principle, same
    // pattern as the queue/trail banners); submitting still works — the API defaults the profile.
    apiJson(ProfileList, "/profiles")
      .then((p) => setProfiles(p.items))
      .catch((e: unknown) => {
        setProfiles([]);
        setProfilesFailed(e instanceof ApiFailure ? e.code : "RESPONSE_INVALID");
      });
  }, []);

  if (loading) {
    // never show the auditor read-only notice to an operator during the session fetch flash
    return (
      <div className="stack">
        <h1>New task</h1>
        <p className="muted">Loading…</p>
      </div>
    );
  }
  if (!isOperator) {
    return (
      <div className="stack">
        <h1>New task</h1>
        <p className="notice">Auditor mode is read-only: task submission is disabled.</p>
      </div>
    );
  }

  async function onSubmit(e: FormEvent<HTMLFormElement>): Promise<void> {
    e.preventDefault();
    if (busyRef.current) return;
    const form = new FormData(e.currentTarget);
    const instruction = String(form.get("instruction") ?? "").trim();
    if (!instruction) {
      setError("Describe what to do in plain language, e.g. create a customer for ACME.");
      return;
    }
    busyRef.current = true;
    setBusy(true);
    setError(null);
    try {
      const task = await apiJson(
        TaskView,
        "/tasks",
        {
          method: "POST",
          headers: { "idempotency-key": key },
          body: { instruction, target_profile: String(form.get("target_profile") ?? "") || undefined },
        },
      );
      router.replace(`/tasks/${task.id}`);
    } catch (err) {
      if (err instanceof ApiFailure) setError(`${err.code}: ${err.message}`);
      else setError("The task could not be submitted.");
      setBusy(false);
      busyRef.current = false;
    }
  }

  return (
    <div className="stack">
      <h1>New task</h1>
      <form className="card stack" onSubmit={(e) => void onSubmit(e)}>
        <p>
          <label htmlFor="instruction">Task request</label>
          <textarea id="instruction" name="instruction" rows={4} cols={70} maxLength={2000} />
        </p>
        <p>
          <label htmlFor="target_profile">Target profile</label>{" "}
          <select id="target_profile" name="target_profile" defaultValue={profiles[0]?.id ?? ""}>
            {profiles.map((p) => (
              <option key={p.id} value={p.id}>
                {p.display_name}
              </option>
            ))}
          </select>
        </p>
        {profilesFailed ? (
          <p role="alert" className="error-banner error-state">
            <code className="chip">{profilesFailed}</code> The console could not load the profile
            list — submitting will use the default profile.
          </p>
        ) : null}
        {error ? (
          <p role="alert" className="error-banner error-state">
            {error}
          </p>
        ) : null}
        <p>
          <button type="submit" disabled={busy}>
            Start task
          </button>
        </p>
      </form>
    </div>
  );
}
