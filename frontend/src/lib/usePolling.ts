"use client";
// Polling is the correctness path (no Redis, no websockets): a fixed-interval refetch loop with a
// health signal. Two consecutive failures flip the status to "reconnecting"; success returns "live".
// Terminal task states stop the loop (design declaration: AI Interface Patterns).
import { useCallback, useEffect, useRef, useState } from "react";

export type PollStatus = "live" | "reconnecting" | "stopped";

export function usePolling(
  tick: () => Promise<void>,
  opts: { intervalMs?: number; enabled: boolean },
): PollStatus {
  const { intervalMs = 2000, enabled } = opts;
  const [status, setStatus] = useState<PollStatus>(enabled ? "live" : "stopped");
  const failures = useRef(0);
  const tickRef = useRef(tick);
  tickRef.current = tick;
  const stopped = useRef(false);

  useEffect(() => {
    if (!enabled) {
      setStatus("stopped");
      return;
    }
    stopped.current = false;
    setStatus("live");
    let timer: ReturnType<typeof setTimeout>;
    let active = true;
    const loop = async () => {
      if (!active || stopped.current) return;
      try {
        await tickRef.current();
        if (!active) return;
        failures.current = 0;
        setStatus("live");
      } catch {
        if (!active) return;
        failures.current += 1;
        if (failures.current >= 2) setStatus("reconnecting");
      }
      if (active && !stopped.current) timer = setTimeout(loop, intervalMs);
    };
    timer = setTimeout(loop, intervalMs);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [enabled, intervalMs]);

  const stop = useCallback(() => {
    stopped.current = true;
  }, []);
  useEffect(() => stop, [stop]);
  return status;
}
