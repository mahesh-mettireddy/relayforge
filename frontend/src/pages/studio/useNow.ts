import { useEffect, useState } from "react";

/** Longest single timer. The clock also re-reads on every expiry and when the tab becomes visible again. */
export const MAX_TICK_MS = 30_000;

/**
 * A clock that re-renders the caller at the earliest future expiry (capped at MAX_TICK_MS), and when the page
 * becomes visible. The timer is cleared on unmount and whenever the inputs change.
 */
export function useNow(expiries: readonly number[]): number {
  const [now, setNow] = useState(() => Date.now());
  const key = expiries.join(",");
  // Arm one timer for the earliest expiry after the clock value shown. An expiry already past (new data) fires at
  // once. Each tick changes `now`, which re-arms the timer.
  useEffect(() => {
    const pending = expiries.filter((e) => e > now);
    if (pending.length === 0) return;
    const delay = Math.max(0, Math.min(Math.min(...pending) - Date.now() + 1, MAX_TICK_MS));
    const timer = setTimeout(() => setNow(Date.now()), delay);
    return () => clearTimeout(timer);
    // `key` stands for the contents of `expiries`.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, now]);
  useEffect(() => {
    const onVisible = () => {
      if (document.visibilityState === "visible") setNow(Date.now());
    };
    document.addEventListener("visibilitychange", onVisible);
    return () => document.removeEventListener("visibilitychange", onVisible);
  }, []);
  return now;
}
