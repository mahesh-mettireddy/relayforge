import { CircleCheck, CircleHelp, CircleX, SkipForward, TriangleAlert, type LucideIcon } from "lucide-react";
import type { Outcome } from "./lib";

const MAP: Record<Outcome, { label: string; Icon: LucideIcon; cls: string }> = {
  PASS: { label: "PASS", Icon: CircleCheck, cls: "text-success border-success" },
  FAIL: { label: "FAIL", Icon: CircleX, cls: "text-danger border-danger" },
  INCONCLUSIVE: { label: "INCONCLUSIVE", Icon: CircleHelp, cls: "text-waiting border-waiting border-dashed" },
  ERROR: { label: "ERROR", Icon: TriangleAlert, cls: "text-danger border-danger border-double border-4" },
  SKIPPED: { label: "SKIPPED", Icon: SkipForward, cls: "text-neutral border-neutral border-dotted border-2" },
  UNKNOWN: { label: "UNKNOWN", Icon: CircleHelp, cls: "text-neutral border-neutral border-dotted border-2" },
};

/** PASS, FAIL and INCONCLUSIVE are distinct by text, icon and border style (UI-116). Only PASS is styled as success. */
export function ResultBadge({ outcome }: { outcome: Outcome }) {
  const { label, Icon, cls } = MAP[outcome];
  return (
    <span data-outcome={outcome} className={`console-badge inline-flex min-h-6 items-center gap-1.5 rounded-full border px-2.5 text-xs font-semibold ${cls}`}>
      <Icon aria-hidden="true" size={13} />
      {label}
    </span>
  );
}
