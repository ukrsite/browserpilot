"use client";
// One stable Idempotency-Key per rendered submission form (API contract 4.1 / TC-15.6): a double
// click or a retry of the same render carries the same key, so the database replays instead of
// duplicating. A fresh form render gets a fresh key.
import { useRef } from "react";

export function useIdempotencyKey(): string {
  const ref = useRef<string | null>(null);
  if (ref.current === null) {
    ref.current =
      typeof crypto !== "undefined" && "randomUUID" in crypto
        ? crypto.randomUUID()
        : `f-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 18)}`;
  }
  return ref.current;
}
