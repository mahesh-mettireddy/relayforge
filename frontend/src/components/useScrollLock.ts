import { useEffect } from "react";

/** Class defined in src/styles/index.css. A class in the bundled stylesheet needs no inline style, so style-src 'self' holds. */
export const SCROLL_LOCK_CLASS = "rf-scroll-locked";

/** CSS custom property read by the lock rule. Set through the CSSOM, which style-src does not restrict (no inline style attribute or element). */
export const SCROLLBAR_GAP_VAR = "--rf-scrollbar-gap";

let holders = 0;

/** Locks body scroll while mounted. Counted, so nested modals keep the lock until the last one closes. */
export function useScrollLock(active = true): void {
  useEffect(() => {
    if (!active) return;
    holders += 1;
    if (holders === 1) {
      // Measure before overflow is hidden. The vanished scrollbar is replaced by padding so the layout does not jump.
      const gap = Math.max(0, window.innerWidth - document.documentElement.clientWidth);
      document.body.style.setProperty(SCROLLBAR_GAP_VAR, `${gap}px`);
    }
    document.body.classList.add(SCROLL_LOCK_CLASS);
    return () => {
      holders -= 1;
      if (holders <= 0) {
        holders = 0;
        document.body.classList.remove(SCROLL_LOCK_CLASS);
        document.body.style.removeProperty(SCROLLBAR_GAP_VAR);
      }
    };
  }, [active]);
}
