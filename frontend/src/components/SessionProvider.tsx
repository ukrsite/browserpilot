"use client";
// Client session context: loads GET /api/auth/session (and re-checks it whenever the route
// changes, so a login performed on /login hydrates the CSRF token before /tasks can mutate),
// exposes the role so views render zero mutating controls for auditors, and bounces to
// /login?reason=expired when the cookie exists but the database no longer honours it.
import { createContext, useCallback, useContext, useEffect, useState, type ReactNode } from "react";
import { usePathname, useRouter } from "next/navigation";
import { apiJson, setCsrf } from "@/lib/api";
import { SessionView } from "@/lib/schemas";

export type Session = { user: SessionView["user"] } | null;

const Ctx = createContext<{ session: Session; loading: boolean }>({ session: null, loading: true });

export function useSession(): { session: Session; loading: boolean } {
  return useContext(Ctx);
}

export function SessionProvider({ children }: { children: ReactNode }): ReactNode {
  const router = useRouter();
  const pathname = usePathname();
  const [session, setSession] = useState<Session>(null);
  const [loading, setLoading] = useState(true);

  const load = useCallback(
    () => {
      apiJson(SessionView, "/auth/session")
        .then((s) => {
          setCsrf(s.csrf_token);
          setSession({ user: s.user });
          setLoading(false);
        })
        .catch(() => {
          setSession(null);
          setLoading(false);
          // middleware already bounced cookie-less visitors server-side, so a client-observed 401
          // here means the browser SENT a session cookie the API rejected — an expired (or revoked)
          // session. The cookie is httpOnly (JS cannot read it); the reason param is decided by
          // reachability, not by document.cookie. The login page renders the notice from it.
          if (pathname === "/login") return;
          router.replace("/login?reason=expired");
        });
    },
    [pathname, router],
  );

  useEffect(() => {
    load();
  }, [load]);

  return <Ctx.Provider value={{ session, loading }}>{children}</Ctx.Provider>;
}
