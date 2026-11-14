"use client";
// Console navigation. Rendered AFTER <main> in the DOM and lifted visually on top by the shell's
// flex `order` rule, so the tab sequence is skip link → content → nav last (FR-77 invariant:
// TC-23.1 (mvp); characterized by ui-modernization TC-1.4). Never reorder these nodes here — the
// DOM order is the contract, the visual lift lives in globals.css alone.
import Link from "next/link";
import { usePathname } from "next/navigation";
import type { ReactNode } from "react";
import { useSession } from "./SessionProvider";

export function Nav(): ReactNode {
  const { session } = useSession();
  const pathname = usePathname();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";
  // /tasks/<id> and its verification sub-route belong to the Tasks section (Gate 2 delta nit);
  // /tasks/new is its own nav entry, so it must not also light up Tasks.
  const isTasks =
    pathname === "/tasks" || (pathname.startsWith("/tasks/") && !pathname.startsWith("/tasks/new"));
  return (
    <header className="nav">
      <nav aria-label="Console">
        <Link href="/tasks" aria-current={isTasks ? "page" : undefined}>Tasks</Link>
        {isOperator ? (
          <Link href="/tasks/new" aria-current={pathname === "/tasks/new" ? "page" : undefined}>
            New task
          </Link>
        ) : null}
        <Link href="/approvals" aria-current={pathname.startsWith("/approvals") ? "page" : undefined}>
          Approvals
        </Link>
        <Link href="/audit" aria-current={pathname === "/audit" ? "page" : undefined}>Audit</Link>
        {/* route handler that only redirects — prefetching it is pointless noise; it is also
            meaningless without a session, so it never renders on the login page (Gate 8 info) */}
        {session ? (
          <Link href="/logout" prefetch={false}>Log out</Link>
        ) : null}
      </nav>
      <span className="spacer" />
      {session ? (
        <span className="row">
          <span className="chip">{session.user.username}</span>
          <span className="muted">{session.user.role}</span>
        </span>
      ) : null}
    </header>
  );
}
