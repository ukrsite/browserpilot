"use client";
// mistral S7 — single orchestrated route fade for console-to-console navigation.
// Client wrapper only: it renders its children unchanged (no extra DOM node), so the shell's
// DOM order (main, then nav) is untouched. Degrades to a plain navigation when the View
// Transitions API is missing or throws. No inline styles, no cookies/storage, no logging.
import { useEffect, type ReactNode } from "react";
import { useRouter } from "next/navigation";

type TransitionDocument = Document & { startViewTransition?: (cb: () => void) => unknown };

/** Run `update` exactly once, inside a same-document view transition when the API exists. */
export function runViewTransition(update: () => void): void {
  let ran = false;
  const once = (): void => {
    if (ran) return;
    ran = true;
    update();
  };
  const doc = document as TransitionDocument;
  if (typeof doc.startViewTransition !== "function") {
    once();
    return;
  }
  try {
    const t = doc.startViewTransition(once) as
      | { ready?: Promise<unknown>; updateCallbackDone?: Promise<unknown>; finished?: Promise<unknown> }
      | undefined;
    // swallow the transition's own rejections (a skipped or throwing update) — navigation already ran or failed visibly
    t?.ready?.catch(() => undefined);
    t?.updateCallbackDone?.catch(() => undefined);
    t?.finished?.catch(() => undefined);
  } catch {
    once();
  }
}

/** True only for a plain, same-origin, primary-button click on a console link. */
export function shouldInterceptClick(event: MouseEvent, anchor: HTMLAnchorElement | null): boolean {
  if (!anchor) return false;
  // keyboard-generated click (Enter on a focused link) carries detail 0: no transition for keyboard actions
  if (event.detail === 0) return false;
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return false;
  if (anchor.target && anchor.target !== "_self") return false;
  if (anchor.hasAttribute("download")) return false;
  if (anchor.origin !== window.location.origin) return false;
  const path = anchor.pathname;
  if (path === "/logout" || path === "/login" || path.startsWith("/api/")) return false;
  // hash-only links (same path and query) keep the browser's native in-page jump
  if (anchor.hash && path === window.location.pathname && anchor.search === window.location.search) return false;
  return true;
}

export function ViewTransition({ children }: { children: ReactNode }): ReactNode {
  const router = useRouter();
  useEffect(() => {
    const onClick = (event: MouseEvent): void => {
      const target = event.target as Element | null;
      const anchor = (target?.closest?.("a") ?? null) as HTMLAnchorElement | null;
      if (!shouldInterceptClick(event, anchor)) return;
      // capture phase + stopPropagation: Next's <Link> handler (React root) never sees this click,
      // so the navigation happens exactly once, inside the transition
      event.preventDefault();
      event.stopPropagation();
      const url = `${anchor!.pathname}${anchor!.search}${anchor!.hash}`;
      runViewTransition(() => router.push(url));
    };
    document.addEventListener("click", onClick, true);
    return () => document.removeEventListener("click", onClick, true);
  }, [router]);
  return <>{children}</>;
}
