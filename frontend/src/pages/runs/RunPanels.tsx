import { secureContextText } from "../../api/errors";
import type { ColumnDef } from "@tanstack/react-table";
import { useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { scopedKey } from "../../api/queryKeys";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DataTable } from "../../components/DataTable";
import { Pagination } from "../../components/Pagination";
import { StatusBadge } from "../../components/StatusBadge";
import { useSession } from "../../session/SessionProvider";
import {
  type ActionView,
  actionStatusKey,
  artifactDownloadHref,
  isUncertain,
  newIdempotencyKey,
  QueryBoundary,
  Time,
  toSafeArtifact,
  type SafeArtifact,
} from "./runModel";
import { useCursor } from "./useCursor";

const PAGE = 25;

export function actionsKey(runId: string, cursor?: string) {
  return ["GET", "/v1/runs/{id}/actions", { id: runId, cursor }] as const;
}

type Resolution = "VERIFY_NOW" | "CONFIRM_SUCCESS" | "CONFIRM_NO_EFFECT" | "MARK_FAILED";
const RESOLUTIONS: { value: Resolution; label: string }[] = [
  { value: "VERIFY_NOW", label: "Verify now (read the external system)" },
  { value: "CONFIRM_SUCCESS", label: "Confirm success (manual attestation, needs evidence)" },
  { value: "CONFIRM_NO_EFFECT", label: "Confirm no effect (manual attestation, needs evidence)" },
  { value: "MARK_FAILED", label: "Mark failed" },
];

/** Reconcile an uncertain action (UI-71). The request is a request: the outcome shows only once the server has applied it. */
function ReconcileControl({ action, runId, allowed }: { action: ActionView; runId: string; allowed: boolean }) {
  const [open, setOpen] = useState(false);
  const [resolution, setResolution] = useState<Resolution>("VERIFY_NOW");
  const [reason, setReason] = useState("");
  const [evidence, setEvidence] = useState("");
  const { scope } = useSession();
  const qc = useQueryClient();
  const needsEvidence = resolution === "CONFIRM_SUCCESS" || resolution === "CONFIRM_NO_EFFECT";
  const m = useApiMutation({
    mutator: (client) =>
      client.POST("/v1/actions/{id}/reconcile", {
        params: { path: { id: action.id }, header: { "Idempotency-Key": newIdempotencyKey(), "If-Match": `"${action.revision}"` } },
        body: {
          resolution,
          reason: reason.trim(),
          ...(needsEvidence ? { evidence_refs: [{ artifact_id: evidence.trim(), locator: null, revision: null }] } : {}),
        },
      }),
    onSuccess: () => {
      if (scope) void qc.invalidateQueries({ queryKey: scopedKey(scope, "GET", "/v1/runs/{id}/actions") });
    },
  });
  if (!isUncertain(action)) return null;
  if (!allowed) return <p className="text-xs text-muted">Reconciliation needs the action:reconcile permission, which you do not have.</p>;
  const invalid = reason.trim().length === 0 || (needsEvidence && evidence.trim().length === 0);
  const conflict = m.error?.display.kind === "conflict";
  return (
    <div className="mt-2">
      {m.isSuccess ? (
        <p role="status" className="text-sm">
          Reconciliation requested and acknowledged. It is not resolved yet. The action keeps its status until the server applies it.
        </p>
      ) : (
        <button type="button" onClick={() => setOpen(true)} className="min-h-8 rounded-md border border-line px-3 text-sm">
          Reconcile
        </button>
      )}
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Reconcile uncertain action"
        description={`Action ${action.id} on ${action.capability.key}. A manual confirmation is stored as an attestation and does not count as verified.`}
        confirmLabel={m.isPending ? "Sending" : "Request reconciliation"}
        busy={m.isPending || invalid}
        onConfirm={() => m.mutate(undefined, { onSuccess: () => setOpen(false) })}
      >
        <div className="grid gap-2 text-sm">
          <label className="grid gap-1">
            Resolution
            <select value={resolution} onChange={(e) => setResolution(e.target.value as Resolution)} className="min-h-8 rounded-md border border-line bg-surface px-2">
              {RESOLUTIONS.map((r) => (
                <option key={r.value} value={r.value}>
                  {r.label}
                </option>
              ))}
            </select>
          </label>
          <label className="grid gap-1">
            Reason
            <textarea value={reason} maxLength={2000} onChange={(e) => setReason(e.target.value)} className="min-h-16 rounded-md border border-line bg-surface p-2" />
          </label>
          {needsEvidence ? (
            <label className="grid gap-1">
              Evidence artifact ID
              <input value={evidence} onChange={(e) => setEvidence(e.target.value)} className="mono min-h-8 rounded-md border border-line bg-surface px-2" />
            </label>
          ) : null}
          {m.isError ? (
            <p role="alert" className="text-danger">
              {secureContextText(m.error?.display) ?? (conflict ? "The action changed. Reload and review it again before reconciling." : "The request failed. Nothing was changed.")}
              {m.error?.display.requestId ? ` Request ID: ${m.error.display.requestId}` : ""}
            </p>
          ) : null}
        </div>
      </ConfirmDialog>
      <span className="sr-only">{runId}</span>
    </div>
  );
}

/** Actions with attempts and receipts. Shows no action arguments: the contract view carries none and none are rendered. */
export function ActionsPanel({ runId, canReconcile, selectedId, onSelect }: { runId: string; canReconcile: boolean; selectedId?: string | undefined; onSelect?: ((a: ActionView) => void) | undefined }) {
  const cur = useCursor();
  const query = useApiQuery({
    key: actionsKey(runId, cur.cursor),
    fetcher: (client, signal) =>
      client.GET("/v1/runs/{id}/actions", { params: { path: { id: runId }, query: { limit: PAGE, ...(cur.cursor ? { cursor: cur.cursor } : {}) } }, signal }),
    refetchInterval: 15000,
  });
  return (
    <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/actions" label="Actions">
      {(page) => (
        <div>
          {page.items.length === 0 ? (
            <p role="status" className="text-muted">
              No actions have been proposed for this run.
            </p>
          ) : (
            <ul className="grid gap-3">
              {page.items.map((a) => (
                <li key={a.id} className={`rounded-md border p-3 ${a.id === selectedId ? "border-focus" : "border-line"}`}>
                  <div className="flex flex-wrap items-center gap-2">
                    <StatusBadge status={actionStatusKey(a)} detail={a.status} />
                    <span className="font-medium">{a.capability.key}</span>
                    <span className="text-xs text-muted">v{a.capability.version}</span>
                    <span className="text-xs text-muted">{a.effect_class}, risk {a.risk_class}</span>
                    {onSelect ? (
                      <button type="button" onClick={() => onSelect(a)} className="ml-auto min-h-8 rounded-md border border-line px-2 text-sm">
                        Inspect<span className="sr-only"> action {a.id}</span>
                      </button>
                    ) : null}
                  </div>
                  <p className="mono mt-1 text-xs break-all text-muted">{a.id}</p>
                  <ActionDetail a={a} />
                  <ReconcileControl action={a} runId={runId} allowed={canReconcile} />
                </li>
              ))}
            </ul>
          )}
          <Pagination
            hasPrevious={cur.hasPrevious}
            hasNext={Boolean(page.next_cursor)}
            onPrevious={cur.previous}
            onNext={() => page.next_cursor && cur.next(page.next_cursor)}
            busy={query.isFetching}
          />
        </div>
      )}
    </QueryBoundary>
  );
}

export function ActionDetail({ a }: { a: ActionView }) {
  return (
    <div className="mt-2 grid gap-1 text-sm">
      <div>
        Destination: <span className="mono">{a.destination}</span>
      </div>
      <div>
        Updated <Time value={a.updated_at} />
        {a.status_reason ? `, reason ${a.status_reason}` : ""}
      </div>
      {a.receipt ? (
        <div>
          Receipt: <span className="mono">{a.receipt.verification_state}</span>
          {a.receipt.attested ? " (manual attestation, not verified)" : ""}
          {a.receipt.external_reference ? (
            <>
              , reference <span className="mono">{a.receipt.external_reference}</span>
            </>
          ) : null}
          , verified at <Time value={a.receipt.verified_at} />
        </div>
      ) : (
        <div className="text-muted">No receipt recorded.</div>
      )}
      {a.attempts.length > 0 ? (
        <ol className="list-decimal pl-5">
          {a.attempts.map((t) => (
            <li key={t.attempt_no}>
              Attempt {t.attempt_no}: {t.state}, started <Time value={t.started_at} />
              {t.finished_at ? (
                <>
                  , finished <Time value={t.finished_at} />
                </>
              ) : (
                ", not finished"
              )}
              {t.error_code ? `, error ${t.error_code}` : ""}
              {t.retryable ? ", retryable" : ""}
            </li>
          ))}
        </ol>
      ) : (
        <div className="text-muted">No attempts.</div>
      )}
    </div>
  );
}

const artifactColumns: ColumnDef<SafeArtifact, unknown>[] = [
  { id: "name", header: "Artifact", accessorFn: (a) => a.name ?? a.id },
  { id: "type", header: "Type", accessorFn: (a) => a.mediaType ?? "UNKNOWN" },
  { id: "size", header: "Size (bytes)", accessorFn: (a) => (a.sizeBytes === undefined ? "UNKNOWN" : a.sizeBytes) },
  { id: "created", header: "Created", accessorFn: (a) => a.createdAt ?? "UNKNOWN" },
  {
    id: "open",
    header: "Access",
    enableSorting: false,
    cell: ({ row }) => (
      <a href={artifactDownloadHref(row.original.id)} download className="underline">
        Download<span className="sr-only"> artifact {row.original.name ?? row.original.id}</span>
      </a>
    ),
  },
];

/** Artifacts of a run. Only whitelisted metadata is shown and downloads go through the authorized API route. */
export function ArtifactsPanel({ runId }: { runId: string }) {
  const cur = useCursor();
  const query = useApiQuery({
    key: ["GET", "/v1/runs/{id}/artifacts", { id: runId, cursor: cur.cursor }],
    fetcher: (client, signal) =>
      client.GET("/v1/runs/{id}/artifacts", { params: { path: { id: runId }, query: { limit: PAGE, ...(cur.cursor ? { cursor: cur.cursor } : {}) } }, signal }),
  });
  return (
    <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/artifacts" label="Artifacts">
      {(page) => {
        const items = page.items.map(toSafeArtifact).filter((x): x is SafeArtifact => x !== undefined);
        return (
          <div>
            <DataTable columns={artifactColumns} data={items} caption="Run artifacts" getRowId={(a) => a.id} emptyTitle="No artifacts" emptyReason="This run has produced no artifacts." />
            <Pagination hasPrevious={cur.hasPrevious} hasNext={Boolean(page.next_cursor)} onPrevious={cur.previous} onNext={() => page.next_cursor && cur.next(page.next_cursor)} busy={query.isFetching} />
          </div>
        );
      }}
    </QueryBoundary>
  );
}
