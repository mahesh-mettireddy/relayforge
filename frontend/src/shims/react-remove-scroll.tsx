import { type ElementType, type ReactNode, type Ref, forwardRef, useCallback, useEffect, useRef } from "react";
import { useScrollLock } from "../components/useScrollLock";

/**
 * Replacement for `react-remove-scroll` (aliased in vite.config.ts). The original injects an inline <style> element
 * to lock body scroll, which a static `style-src 'self'` policy blocks. This keeps the contract Radix relies on
 * (render the `as` element with the children) and covers the three behaviors of the original without inline styles:
 *  - body scroll lock with a class from the bundled stylesheet
 *  - scrollbar-gap compensation (padding set from a CSS variable, see useScrollLock)
 *  - wheel and touch scrolling is blocked outside every open lock, so other scroll containers and the page behind
 *    the overlay cannot scroll. Scrolling inside an open lock element is untouched.
 * `shards` (Radix passes the dialog content, which is a sibling of the overlay) count as inside the lock.
 * `allowPinchZoom` and `inert` only matter to the original's event handling and are ignored.
 */
type Shard = { current: HTMLElement | null };
type Props = { as?: ElementType; children?: ReactNode; className?: string; enabled?: boolean; shards?: readonly Shard[] };

/** Inside-checks of every open lock. Nested dialogs are portaled siblings, so each must count as inside for the others. */
const active = new Set<(target: Node) => boolean>();
let listening = false;

function blockOutside(e: Event): void {
  const target = e.target;
  if (!(target instanceof Node)) return;
  for (const inside of active) if (inside(target)) return;
  if (e.cancelable) e.preventDefault();
}

function listen(): void {
  if (listening) return;
  listening = true;
  document.addEventListener("wheel", blockOutside, { passive: false });
  document.addEventListener("touchmove", blockOutside, { passive: false });
}

function unlisten(): void {
  if (!listening || active.size > 0) return;
  listening = false;
  document.removeEventListener("wheel", blockOutside);
  document.removeEventListener("touchmove", blockOutside);
}

export const RemoveScroll = forwardRef<HTMLElement, Props>(function RemoveScroll(
  { as: As = "div", children, className, enabled = true, shards },
  ref,
) {
  useScrollLock(enabled);
  const node = useRef<HTMLElement | null>(null);
  const setRef = useCallback(
    (el: HTMLElement | null) => {
      node.current = el;
      if (typeof ref === "function") ref(el);
      else if (ref) ref.current = el;
    },
    [ref],
  );
  const shardsRef = useRef(shards);
  useEffect(() => {
    shardsRef.current = shards;
  });
  useEffect(() => {
    if (!enabled) return;
    const inside = (target: Node) =>
      Boolean(node.current?.contains(target)) || (shardsRef.current ?? []).some((s) => Boolean(s.current?.contains(target)));
    active.add(inside);
    listen();
    return () => {
      active.delete(inside);
      unlisten();
    };
  }, [enabled]);
  return (
    <As ref={setRef as Ref<HTMLElement>} className={className}>
      {children}
    </As>
  );
});

export default RemoveScroll;
