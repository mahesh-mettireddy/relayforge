import { useRef } from "react";

/**
 * Radix returns focus only to a Dialog.Trigger. These dialogs are opened from app state, so remember the
 * opener when focus moves into the dialog and restore it on close (WCAG 2.4.3).
 */
export function useRestoreFocus() {
  const opener = useRef<HTMLElement | null>(null);
  return {
    onOpenAutoFocus: () => {
      opener.current = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    },
    onCloseAutoFocus: (e: Event) => {
      if (!opener.current) return;
      e.preventDefault();
      opener.current.focus();
    },
  };
}
