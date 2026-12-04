import { secureContextText } from "../../api/errors";
import type { components } from "../../api/generated/schema";
import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { useApiMutation, useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { Pagination } from "../../components/Pagination";
import { useSession } from "../../session/SessionProvider";
import { newIdempotencyKey, QueryBoundary, Time, toRecord } from "./runModel";
import { useCursor } from "./useCursor";

interface AuditRow {
  key: string;
  type: string;
  at: string | undefined;
  actor: string | undefined;
  outcome: string | undefined;
}

/** Project typed audit fields without exposing the event's auxiliary data. */
function toAuditRow(event: components["schemas"]["AuditEvent"]): AuditRow {
  return {
    key: event.id,
    type: event.event_type,
    at: event.occurred_at,
    actor: event.actor_principal_id ? `${event.actor_kind} ${event.actor_principal_id}` : event.actor_kind,
    outcome: event.decision ?? undefined,
  };
}

const columns: ColumnDef<AuditRow, unknown>[] = [
  { id: "at", header: "Time", accessorFn: (r) => r.at ?? "", cell: ({ row }) => <Time value={row.original.at} /> },
  { id: "type", header: "Event", accessorFn: (r) => r.type },
  { id: "actor", header: "Actor", accessorFn: (r) => r.actor ?? "UNKNOWN" },
  { id: "outcome", header: "Outcome", accessorFn: (r) => r.outcome ?? "UNKNOWN" },
];

/** Audit export of this run, from its creation to now (the contract requires a time window). A 202 only means the request was accepted. READY is shown only when the status endpoint says so (UI-110). */
function AuditExportControl({ runId, runCreatedAt }: { runId: string; runCreatedAt: string }) {
  const { can } = useSession();
  const [exportId, setExportId] = useState<string | undefined>();
  const start = useApiMutation({
    mutator: (client) =>
      client.POST("/v1/audit/exports", { params: { header: { "Idempotency-Key": newIdempotencyKey() } }, body: { filter: { from: runCreatedAt, to: new Date().toISOString(), run_id: runId }, format: "ndjson" } }),
    onSuccess: (d) => {
      const id = toRecord(d)?.id;
      if (typeof id === "string") setExportId(id);
    },
  });
  const status = useApiQuery({
    key: ["GET", "/v1/audit/exports/{id}", { id: exportId }],
    enabled: exportId !== undefined,
    fetcher: (client, signal) => client.GET("/v1/audit/exports/{id}", { params: { path: { id: exportId ?? "" } }, signal }),
    refetchInterval: (q) => (toRecord(q.state.data)?.state === "READY" ? false : 3000),
  });
  if (!can("audit:export")) return <p className="text-sm text-muted">Audit export needs the audit:export permission, which you do not have.</p>;
  const record = toRecord(status.data);
  const state = typeof record?.state === "string" ? record.state : undefined;
  const link = typeof record?.artifact_id === "string" ? record.artifact_id : undefined;
  return (
    <div className="mb-3 flex flex-wrap items-center gap-3">
      <button type="button" disabled={start.isPending || (exportId !== undefined && state !== "READY" && state !== "FAILED")} onClick={() => start.mutate()} className="min-h-8 rounded-md border border-line px-3 text-sm disabled:opacity-50">
        Request audit export
      </button>
      {start.isError ? <span role="alert">{secureContextText(start.error.display) ?? "The export request failed. Nothing was created."}</span> : null}
      {exportId && state !== "READY" ? (
        <span role="status">Export requested. Status: {status.unavailable ? "UNAVAILABLE" : (state ?? "pending, not ready")}. It is not ready yet.</span>
      ) : null}
      {state === "READY" && link ? (
        <a className="underline" href={`/v1/artifacts/${encodeURIComponent(link)}?download=true`} download>
          Download export
        </a>
      ) : null}
      {state === "READY" && !link ? <span role="status">Export is ready, but the server returned no download reference.</span> : null}
    </div>
  );
}

export function AuditPanel({ runId, runCreatedAt }: { runId: string; runCreatedAt: string }) {
  const cur = useCursor();
  const query = useApiQuery({
    key: ["GET", "/v1/audit", { run_id: runId, cursor: cur.cursor }],
    fetcher: (client, signal) => client.GET("/v1/audit", { params: { query: { run_id: runId, limit: 25, ...(cur.cursor ? { cursor: cur.cursor } : {}) } }, signal }),
  });
  return (
    <div>
      <AuditExportControl runId={runId} runCreatedAt={runCreatedAt} />
      <QueryBoundary query={query} endpoint="GET /v1/audit" label="Audit trail">
        {(page) => (
          <>
            <DataTable columns={columns} data={page.items.map(toAuditRow)} caption="Audit events for this run" getRowId={(r) => r.key} emptyTitle="No audit events" emptyReason="No audit events are recorded for this run." />
            <Pagination hasPrevious={cur.hasPrevious} hasNext={Boolean(page.next_cursor)} onPrevious={cur.previous} onNext={() => page.next_cursor && cur.next(page.next_cursor)} busy={query.isFetching} />
          </>
        )}
      </QueryBoundary>
    </div>
  );
}
