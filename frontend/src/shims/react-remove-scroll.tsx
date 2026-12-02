import { type ElementType, type ReactNode, type Ref, forwardRef } from "react";
import { useScrollLock } from "../components/useScrollLock";

/**
 * Replacement for `react-remove-scroll` (aliased in vite.config.ts). The original injects an inline <style> element
 * to lock body scroll, which a static `style-src 'self'` policy blocks. This keeps the contract Radix relies on
 * (render the `as` element with the children) and locks scroll with a class from the bundled stylesheet instead.
 * Extra props (allowPinchZoom, shards, ...) only matter to the original's event handling and are ignored.
 */
type Props = { as?: ElementType; children?: ReactNode; className?: string; enabled?: boolean };

export const RemoveScroll = forwardRef<HTMLElement, Props>(function RemoveScroll(
  { as: As = "div", children, className, enabled = true },
  ref,
) {
  useScrollLock(enabled);
  return (
    <As ref={ref as Ref<HTMLElement>} className={className}>
      {children}
    </As>
  );
});

export default RemoveScroll;
