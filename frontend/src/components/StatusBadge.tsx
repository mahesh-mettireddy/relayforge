import {
  Ban,
  CircleCheck,
  CircleDashed,
  CircleX,
  Clock,
  History,
  Loader,
  type LucideIcon,
  Pause,
  Send,
  ShieldCheck,
  TriangleAlert,
} from "lucide-react";

/** Status encoding from UI_UX_SPEC section 2.2. Status never relies on colour alone (UI-04). */
export const STATUSES = {
  verified: { label: "Verified", tone: "success", Icon: CircleCheck },
  completed: { label: "Completed", tone: "success", Icon: CircleCheck },
  running: { label: "Running", tone: "neutral", Icon: Loader },
  awaiting_approval: { label: "Awaiting approval", tone: "waiting", Icon: Clock },
  proposed: { label: "Proposed", tone: "neutral", Icon: CircleDashed },
  authorized: { label: "Authorized", tone: "neutral", Icon: ShieldCheck },
  dispatched: { label: "Dispatched, unverified", tone: "waiting", Icon: Send },
  outcome_unknown: { label: "Outcome unknown", tone: "waiting", Icon: TriangleAlert },
  denied: { label: "Denied", tone: "danger", Icon: CircleX },
  failed: { label: "Failed", tone: "danger", Icon: CircleX },
  paused: { label: "Paused", tone: "neutral", Icon: Pause },
  cancelled: { label: "Cancelled", tone: "neutral", Icon: Ban },
  expired: { label: "Expired", tone: "neutral", Icon: Ban },
  currency_mismatch: { label: "Currency mismatch", tone: "danger", Icon: TriangleAlert },
  gated: { label: "Gated", tone: "neutral", Icon: Ban },
  stale: { label: "Stale", tone: "waiting", Icon: History },
} as const satisfies Record<string, { label: string; tone: Tone; Icon: LucideIcon }>;

type Tone = "success" | "waiting" | "danger" | "neutral";
export type StatusKey = keyof typeof STATUSES;

const TONE_CLASS: Record<Tone, string> = {
  success: "text-success border-success",
  waiting: "text-waiting border-waiting",
  danger: "text-danger border-danger",
  neutral: "text-neutral border-neutral",
};

const BORDER_STYLE: Partial<Record<StatusKey, string>> = {
  proposed: "border-dashed",
  awaiting_approval: "border-double border-4",
  outcome_unknown: "border-dotted border-2",
};

export function StatusBadge({ status, detail }: { status: StatusKey; detail?: string }) {
  const { label, tone, Icon } = STATUSES[status];
  const strike = status === "cancelled" || status === "expired" ? "line-through" : "";
  return (
    <span
      data-status={status}
      className={`inline-flex min-h-6 items-center gap-1 rounded-md border px-2 text-xs font-medium ${TONE_CLASS[tone]} ${BORDER_STYLE[status] ?? ""}`}
    >
      <Icon aria-hidden="true" size={14} />
      <span className={strike}>{label}</span>
      {detail ? <span className="mono text-muted">{detail}</span> : null}
    </span>
  );
}
