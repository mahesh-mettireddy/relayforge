import { StatusBadge } from "./StatusBadge";
import { useSession } from "../session/SessionProvider";

export const L2_GATED_TEXT = "L2 governed writes are disabled in this release (ADR-22)";

/** True when the server reports the L1 Shadow release profile (`/v1/me` release_profile). Nothing is assumed client side. */
export function useL2Gated(): boolean {
  return useSession().me?.release_profile === "l1-shadow";
}

/** The label shown where an L2 feature (approval decisions, governed execution, activation publish) would appear. */
export function GatedL2({ feature }: { feature?: string }) {
  return (
    <p data-testid="l2-gated" className="console-gate mt-2 flex flex-wrap items-center gap-2 text-sm">
      <StatusBadge status="gated" />
      <span>{feature ? `${feature}. ` : ""}Gated: {L2_GATED_TEXT}.</span>
    </p>
  );
}
