"use client";
// Login screen (TC-1.1): plain form, server-shaped error text, and the expired-session banner for
// the bounced deep link from the session provider (?reason=expired, TC-1.6#ui).
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { apiFetch, ApiFailure } from "@/lib/api";

export default function LoginPage(): ReactNode {
  const [error, setError] = useState<string | null>(null);
  const [expired, setExpired] = useState(false);
  const [busy, setBusy] = useState(false);
  const busyRef = useRef(false);

  useEffect(() => {
    setExpired(new URLSearchParams(window.location.search).get("reason") === "expired");
  }, []);

  async function onSubmit(e: FormEvent<HTMLFormElement>): Promise<void> {
    e.preventDefault();
    if (busyRef.current) return;
    busyRef.current = true;
    setBusy(true);
    setError(null);
    const form = new FormData(e.currentTarget);
    try {
      await apiFetch("/auth/login", {
        method: "POST",
        body: { username: String(form.get("username") ?? ""), password: String(form.get("password") ?? "") },
      });
      // full-document replace, not router.replace: after login the fresh cookie must be evaluated
      // by the middleware guard + server render anyway, and Next's client router can silently drop
      // SPA transitions when a pre-auth navigation was aborted mid-mount (prefetch 307s on /login)
      window.location.replace("/tasks");
    } catch (err) {
      if (err instanceof ApiFailure && err.status === 401) {
        setError("Invalid username or password.");
      } else if (err instanceof ApiFailure && err.status === 429) {
        // The throttle envelope message ("Too many failed attempts. Try again later.") is
        // enumeration-safe — identical for known and unknown users — so it can be shown verbatim;
        // the Retry-After header itself stays a server-side contract (TC-9.4).
        setError(err.message);
      } else {
        setError("Login failed. Try again.");
      }
      setBusy(false);
      busyRef.current = false;
    }
  }

  return (
    <div className="stack">
      <h1 className="hero">BrowserPilot console</h1>
      {expired ? (
        <p className="notice">Your session expired. Please log in again.</p>
      ) : null}
      {/* method="post": a pre-hydration native submission must never fall back to the GET default,
          which would serialize the credentials into the URL (browser history / proxy logs). With
          post, the un-hydrated form POSTs to the page route and fails as 405 instead of leaking;
          after hydration onSubmit prevents the native path. */}
      <form className="card stack" method="post" onSubmit={(e) => void onSubmit(e)}>
        <p>
          <label htmlFor="username">Username</label>
          <input id="username" name="username" autoComplete="username" required />
        </p>
        <p>
          <label htmlFor="password">Password</label>
          <input id="password" name="password" type="password" autoComplete="current-password" required />
        </p>
        {error ? (
          <p role="alert" className="error-banner error-state">
            {error}
          </p>
        ) : null}
        <p>
          <button type="submit" className="cta" disabled={busy}>
            Log in
          </button>
        </p>
      </form>
    </div>
  );
}
