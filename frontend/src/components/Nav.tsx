"use client";
// Console navigation. Rendered AFTER <main> in the DOM (flex `order` puts it visually on top) so
// the tab sequence from the skip link reaches the table rows without passing nav first (TC-23.1).
import Link from "next/link";
import type { ReactNode } from "react";
import { useSession } from "./SessionProvider";

export function Nav(): ReactNode {
  const { session } = useSession();
  const isOperator = session?.user.role === "operator" || session?.user.role === "admin";
  return (
    <header className="nav">
      <nav aria-label="Console">
        <Link href="/tasks">Tasks</Link>
        {isOperator ? <Link href="/tasks/new">New task</Link> : null}
        <Link href="/approvals">Approvals</Link>
        <Link href="/audit">Audit</Link>
        {/* route handler that only redirects — prefetching it is pointless noise */}
        <Link href="/logout" prefetch={false}>Log out</Link>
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
