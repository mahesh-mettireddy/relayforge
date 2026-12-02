import type { RunStatus } from "../features/runs";
import { StatusBadge, type StatusKey } from "./StatusBadge";

/** Maps the contract's RunStatus to the shared status encoding. The raw value is always shown too. */
const MAP: Record<RunStatus, StatusKey> = {
  CREATED: "running",
  QUEUED: "running",
  PLANNING: "running",
  VALIDATING: "running",
  AWAITING_APPROVAL: "awaiting_approval",
  EXECUTING: "running",
  VERIFYING: "running",
  RETRY_WAIT: "running",
  PAUSING: "running",
  PAUSED: "paused",
  CANCEL_REQUESTED: "running",
  NEEDS_RECONCILIATION: "outcome_unknown",
  COMPLETED: "completed",
  FAILED: "failed",
  DENIED: "denied",
  CANCELLED: "cancelled",
  EXPIRED: "expired",
};

export function RunStatusBadge({ status }: { status: RunStatus }) {
  return <StatusBadge status={MAP[status]} detail={status} />;
}
