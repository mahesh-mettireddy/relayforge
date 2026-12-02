import { useEffect } from "react";

/** Class defined in src/styles/index.css. A class in the bundled stylesheet needs no inline style, so style-src 'self' holds. */
export const SCROLL_LOCK_CLASS = "rf-scroll-locked";

let holders = 0;

/** Locks body scroll while mounted. Counted, so nested modals keep the lock until the last one closes. */
export function useScrollLock(active = true): void {
  useEffect(() => {
    if (!active) return;
    holders += 1;
    document.body.classList.add(SCROLL_LOCK_CLASS);
    return () => {
      holders -= 1;
      if (holders <= 0) {
        holders = 0;
        document.body.classList.remove(SCROLL_LOCK_CLASS);
      }
    };
  }, [active]);
}
