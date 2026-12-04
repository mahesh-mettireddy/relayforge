import type { ReactNode } from "react";
import { Link } from "react-router";
import type { components } from "../../api/generated/schema";
import { ErrorState, ForbiddenState, LoadingState, NotFoundState } from "../../components/PageState";
import { StatusBadge, type StatusKey } from "../../components/StatusBadge";
import { UnavailableState } from "../../components/UnavailableState";
import type { ApiQueryResult } from "../../api/hooks";

export type Run = components["schemas"]["Run"];
export type ActionView = components["schemas"]["ActionView"];
export type Command = components["schemas"]["Command"];
export type CommandType = components["schemas"]["CommandType"];
export type RunEvent = components["schemas"]["RunEvent"];

/** Run statuses after which no steering control is offered (UI_UX_SPEC 8.2: terminal runs have controls removed). */
export const TERMINAL_RUN_STATUSES: ReadonlySet<string> = new Set(["COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED"]);

/** Maps the server run status to the shared status encoding. A completed run is shown as verified only while no effect is unresolved. */
export function runStatusKey(run: Pick<Run, "status" | "unresolved_effect_count">): StatusKey {
  switch (run.status) {
    case "COMPLETED":
      return run.unresolved_effect_count > 0 ? "outcome_unknown" : "verified";
    case "FAILED":
      return "failed";
    case "DENIED":
      return "denied";
    case "CANCELLED":
      return "cancelled";
    case "EXPIRED":
      return "expired";
    case "PAUSED":
    case "PAUSING":
      return "paused";
    case "AWAITING_APPROVAL":
      return "awaiting_approval";
    case "NEEDS_RECONCILIATION":
      return "outcome_unknown";
    case "CANCEL_REQUESTED":
      return "paused";
    default:
      return "running";
  }
}

export function RunStatusBadge({ run }: { run: Pick<Run, "status" | "unresolved_effect_count"> }) {
  return <StatusBadge status={runStatusKey(run)} detail={run.status} />;
}

/**
 * Action status mapping. A proposed, authorized, dispatched and verified action look different (UI-61).
 * Only a verified, non-attested receipt may look verified (UI-108).
 */
export function actionStatusKey(a: Pick<ActionView, "status" | "receipt" | "resolution_basis">): StatusKey {
  const s = a.status.toUpperCase();
  if (s === "VERIFIED" || s === "SUCCEEDED" || s === "COMPLETED") {
    return a.receipt?.verification_state === "VERIFIED_SUCCESS" && !a.receipt.attested && a.resolution_basis !== "MANUAL_ATTESTATION"
      ? "verified"
      : "dispatched";
  }
  if (s.includes("AWAITING_APPROVAL") || s === "PENDING_APPROVAL") return "awaiting_approval";
  if (s.includes("RECONCIL") || s.includes("UNKNOWN") || s === "OUTCOME_UNKNOWN") return "outcome_unknown";
  if (s === "AUTHORIZED" || s === "APPROVED") return "authorized";
  if (s === "DISPATCHED" || s === "EXECUTING" || s === "IN_FLIGHT") return "dispatched";
  if (s === "DENIED" || s === "REJECTED") return "denied";
  if (s === "FAILED") return "failed";
  if (s === "CANCELLED") return "cancelled";
  if (s === "EXPIRED") return "expired";
  return "proposed";
}

export function isUncertain(a: Pick<ActionView, "status" | "receipt">): boolean {
  const s = a.status.toUpperCase();
  return s.includes("RECONCIL") || s.includes("UNKNOWN") || a.receipt?.verification_state === "UNKNOWN" || a.receipt?.verification_state === "DISCREPANCY";
}

export function Time({ value }: { value: string | null | undefined }) {
  if (!value) return <span className="text-muted">UNKNOWN</span>;
  return <time dateTime={value}>{value.replace("T", " ").replace(/\.\d+/, "").replace("Z", " UTC")}</time>;
}

export { newIdempotencyKey } from "../../api/idempotency";

export function runPath(id: string, sub?: "mission" | "context"): string {
  return `/runs/${encodeURIComponent(id)}${sub ? `/${sub}` : ""}`;
}

export function RunLink({ id, children }: { id: string; children?: ReactNode }) {
  return (
    <Link to={runPath(id)} className="mono underline">
      {children ?? id}
    </Link>
  );
}

/**
 * Renders the shared page states for a query: loading skeleton, denied, not found, unavailable, error. UI-37 holds:
 * a 403 and a scoped 404 reveal nothing about the resource.
 */
export function QueryBoundary<D>({
  query,
  endpoint,
  label,
  children,
}: {
  query: ApiQueryResult<D>;
  endpoint: string;
  label: string;
  children: (data: D) => ReactNode;
}) {
  if (query.isPending) return <LoadingState label={`Loading ${label}`} />;
  if (query.unavailable) return <UnavailableState title={`${label} unavailable`} endpoint={endpoint} error={query.displayError} onRetry={() => void query.refetch()} />;
  if (query.isError) {
    const d = query.displayError;
    if (d?.kind === "forbidden") return <ForbiddenState />;
    if (d?.kind === "not_found") return <NotFoundState />;
    return <ErrorState requestId={d?.requestId} onRetry={() => void query.refetch()} />;
  }
  return <>{children(query.data)}</>;
}

/** Keys that could carry a storage location. They are never rendered (UI-109). */
import { looksLikeSecretValue } from "../../api/redaction";

const STORAGE_KEY = /(^|_)(url|uri|href|path|location|bucket|object_key|storage|presigned|signed)(_|$)/i;

export interface SafeArtifact {
  id: string;
  name?: string;
  mediaType?: string;
  sizeBytes?: number;
  checksum?: string;
  createdAt?: string;
}

/** Extracts only display-safe artifact fields. The Artifact schema is a skeleton, so every field is validated. */
export function toSafeArtifact(raw: unknown): SafeArtifact | undefined {
  if (!raw || typeof raw !== "object") return undefined;
  const o = raw as Record<string, unknown>;
  const pick = (...keys: string[]): unknown => {
    for (const k of keys) {
      const v = o[k];
      if (STORAGE_KEY.test(k) || v === undefined || v === null) continue;
      if (typeof v === "string" && looksLikeSecretValue(v)) continue;
      return v;
    }
    return undefined;
  };
  const id = pick("id", "artifact_id");
  if (typeof id !== "string") return undefined;
  const name = pick("original_name", "name", "filename", "display_name");
  const mediaType = pick("media_type", "content_type", "mime_type");
  const size = pick("size_bytes", "size");
  const checksum = pick("checksum", "sha256");
  const createdAt = pick("created_at");
  return {
    id,
    ...(typeof name === "string" ? { name } : {}),
    ...(typeof mediaType === "string" ? { mediaType } : {}),
    ...(typeof size === "number" ? { sizeBytes: size } : {}),
    ...(typeof checksum === "string" ? { checksum } : {}),
    ...(typeof createdAt === "string" ? { createdAt } : {}),
  };
}

/** Authorized download goes through the API path with the session cookie, never a storage URL. */
export function artifactDownloadHref(id: string): string {
  return `/v1/artifacts/${encodeURIComponent(id)}?download=true`;
}

export function toRecord(v: unknown): Record<string, unknown> | undefined {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Record<string, unknown>) : undefined;
}

export function toArray(v: unknown): unknown[] | undefined {
  return Array.isArray(v) ? v : undefined;
}
