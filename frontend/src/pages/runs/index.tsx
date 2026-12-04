import type { ColumnDef } from "@tanstack/react-table";
import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router";
import { useApiQuery } from "../../api/hooks";
import { TechnicalDetails } from "../../components/EvidenceSummary";
import { DataTable } from "../../components/DataTable";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { Pagination } from "../../components/Pagination";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import { AuditPanel } from "./AuditPanel";
import { CommandsPanel } from "./CommandsPanel";
import { ActionsPanel, ArtifactsPanel } from "./RunPanels";
import { ShadowComparisonPanel } from "./ShadowComparisonPanel";
import { QueryBoundary, type Run, RunStatusBadge, runPath, Time } from "./runModel";
import { useCursor } from "./useCursor";

const STATUSES = [
  "CREATED", "QUEUED", "PLANNING", "VALIDATING", "AWAITING_APPROVAL", "EXECUTING", "VERIFYING", "RETRY_WAIT", "PAUSING", "PAUSED",
  "CANCEL_REQUESTED", "NEEDS_RECONCILIATION", "COMPLETED", "FAILED", "DENIED", "CANCELLED", "EXPIRED",
];

interface Filters {
  status: string;
  contract_id: string;
  created_from: string;
  created_to: string;
  q: string;
}
const EMPTY: Filters = { status: "", contract_id: "", created_from: "", created_to: "", q: "" };

const toIso = (local: string): string | undefined => {
  if (!local) return undefined;
  const d = new Date(local);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
};

const columns: ColumnDef<Run, unknown>[] = [
  {
    id: "id",
    header: "Run",
    accessorFn: (r) => r.id,
    cell: ({ row }) => (
      <Link to={runPath(row.original.id)} className="mono underline">
        {row.original.id}
      </Link>
    ),
  },
  { id: "status", header: "Status", accessorFn: (r) => r.status, cell: ({ row }) => <RunStatusBadge run={row.original} /> },
  { id: "mode", header: "Mode", accessorFn: (r) => r.mode },
  { id: "goal", header: "Goal", enableSorting: false, accessorFn: (r) => (r.goal.length > 80 ? `${r.goal.slice(0, 80)}...` : r.goal) },
  { id: "created", header: "Created", accessorFn: (r) => r.created_at, cell: ({ row }) => <Time value={row.original.created_at} /> },
  { id: "pending", header: "Pending commands", accessorFn: (r) => r.pending_command_count },
];

function RunList() {
  const [draft, setDraft] = useState<Filters>(EMPTY);
  const [applied, setApplied] = useState<Filters>(EMPTY);
  const cur = useCursor();
  const navigate = useNavigate();
  const query = useApiQuery({
    key: ["GET", "/v1/runs", { ...applied, cursor: cur.cursor }],
    fetcher: (client, signal) => {
      const from = toIso(applied.created_from);
      const to = toIso(applied.created_to);
      return client.GET("/v1/runs", {
        params: {
          query: {
            limit: 25,
            ...(cur.cursor ? { cursor: cur.cursor } : {}),
            ...(applied.status ? { status: applied.status } : {}),
            ...(applied.contract_id ? { contract_id: applied.contract_id } : {}),
            ...(from ? { created_from: from } : {}),
            ...(to ? { created_to: to } : {}),
            ...(applied.q ? { q: applied.q } : {}),
          },
        },
        signal,
      });
    },
  });
  const set = (k: keyof Filters) => (e: { target: { value: string } }) => setDraft((d) => ({ ...d, [k]: e.target.value }));
  const field = "min-h-8 rounded-md border border-line bg-surface px-2 w-full min-w-0";
  return (
    <>
      <PageHeader title="Run Explorer" description="Search and inspect runs. Filters and paging run on the server." />
      <form
        aria-label="Run filters"
        className="mb-4 grid grid-cols-1 gap-3 sm:grid-cols-3 lg:grid-cols-6"
        onSubmit={(e) => {
          e.preventDefault();
          cur.reset();
          setApplied(draft);
        }}
      >
        <label className="grid gap-1 text-sm">
          Status
          <select className={field} value={draft.status} onChange={set("status")}>
            <option value="">Any status</option>
            {STATUSES.map((s) => (
              <option key={s} value={s}>
                {s}
              </option>
            ))}
          </select>
        </label>
        <label className="grid gap-1 text-sm">
          Contract ID
          <input className={`${field} mono`} value={draft.contract_id} onChange={set("contract_id")} />
        </label>
        <label className="grid gap-1 text-sm">
          Created from
          <input type="datetime-local" className={field} value={draft.created_from} onChange={set("created_from")} />
        </label>
        <label className="grid gap-1 text-sm">
          Created to
          <input type="datetime-local" className={field} value={draft.created_to} onChange={set("created_to")} />
        </label>
        <label className="grid gap-1 text-sm">
          Search
          <input type="search" className={field} value={draft.q} onChange={set("q")} />
        </label>
        <div className="flex items-end gap-2">
          <button type="submit" className="min-h-8 rounded-md border border-focus px-3 font-semibold">
            Apply filters
          </button>
          <button
            type="button"
            className="min-h-8 rounded-md border border-line px-3"
            onClick={() => {
              setDraft(EMPTY);
              setApplied(EMPTY);
              cur.reset();
            }}
          >
            Clear
          </button>
        </div>
      </form>
      <QueryBoundary query={query} endpoint="GET /v1/runs" label="Runs">
        {(page) => (
          <>
            <DataTable
              columns={columns}
              data={page.items}
              caption="Runs. Sorting applies to the loaded page only."
              getRowId={(r) => r.id}
              onRowActivate={(r) => void navigate(runPath(r.id))}
              emptyTitle="No runs match"
              emptyReason="No runs match these filters. This is a result of the query, not a failure."
            />
            <Pagination hasPrevious={cur.hasPrevious} hasNext={Boolean(page.next_cursor)} onPrevious={cur.previous} onNext={() => page.next_cursor && cur.next(page.next_cursor)} busy={query.isFetching} />
          </>
        )}
      </QueryBoundary>
    </>
  );
}

function ReceiptsAndErrors({ runId, canReconcile, mode }: { runId: string; canReconcile: boolean; mode: "receipts" | "errors" }) {
  const query = useApiQuery({
    key: ["GET", "/v1/runs/{id}/actions", { id: runId, view: mode }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/actions", { params: { path: { id: runId }, query: { limit: 100 } }, signal }),
  });
  void canReconcile;
  return (
    <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/actions" label={mode === "receipts" ? "Receipts" : "Errors"}>
      {(page) => {
        if (mode === "receipts") {
          const rows = page.items.filter((a) => a.receipt);
          if (rows.length === 0) return <p role="status" className="text-muted">No receipts are recorded for this run.</p>;
          return (
            <ul className="grid gap-2">
              {rows.map((a) => (
                <li key={a.id} className="rounded-md border border-line p-2 text-sm">
                  <span className="font-medium">{a.capability.key}</span>: <span className="mono">{a.receipt?.verification_state}</span>
                  {a.receipt?.attested ? " (manual attestation, not a verified receipt)" : " (verified by the system)"}
                  <div className="text-xs text-muted">Verified at <Time value={a.receipt?.verified_at} /></div>
                </li>
              ))}
            </ul>
          );
        }
        const rows = page.items.flatMap((a) => a.attempts.filter((t) => t.error_code).map((t) => ({ a, t })));
        if (rows.length === 0) return <p role="status" className="text-muted">No attempt errors are recorded for this run.</p>;
        return (
          <ul className="grid gap-2">
            {rows.map(({ a, t }) => (
              <li key={`${a.id}-${t.attempt_no}`} className="rounded-md border border-line p-2 text-sm">
                {a.capability.key}, attempt {t.attempt_no}: <span className="mono">{t.error_code}</span>
                {t.retryable ? ", retryable" : ", not retryable"}
              </li>
            ))}
          </ul>
        );
      }}
    </QueryBoundary>
  );
}

function TimelinePanel({ runId }: { runId: string }) {
  const query = useApiQuery({
    key: ["GET", "/v1/runs/{id}/actions", { id: runId, view: "timeline" }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/actions", { params: { path: { id: runId }, query: { limit: 100 } }, signal }),
  });
  return (
    <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/actions" label="Timeline">
      {(page) => {
        const entries = page.items
          .flatMap((a) => [
            { at: a.created_at, text: `Action proposed: ${a.capability.key}` },
            ...a.attempts.flatMap((t) => [
              { at: t.started_at, text: `Attempt ${t.attempt_no} started: ${a.capability.key}` },
              ...(t.finished_at ? [{ at: t.finished_at, text: `Attempt ${t.attempt_no} ${t.state}: ${a.capability.key}` }] : []),
            ]),
            ...(a.receipt?.verified_at ? [{ at: a.receipt.verified_at, text: `Receipt ${a.receipt.verification_state}: ${a.capability.key}` }] : []),
          ])
          .sort((x, y) => x.at.localeCompare(y.at));
        if (entries.length === 0) return <p role="status" className="text-muted">No persisted activity yet.</p>;
        return (
          <>
            <ol className="grid gap-1 text-sm" aria-label="Run timeline">
              {entries.map((e, i) => (
                <li key={i}>
                  <Time value={e.at} />: {e.text}
                </li>
              ))}
            </ol>
            <p className="mt-2 text-xs text-muted">Built from persisted actions and attempts. Live events are in Mission Control.</p>
          </>
        );
      }}
    </QueryBoundary>
  );
}

function RunDetail({ id }: { id: string }) {
  const { can } = useSession();
  const query = useApiQuery({
    key: ["GET", "/v1/runs/{id}", { id }],
    fetcher: (client, signal) => client.GET("/v1/runs/{id}", { params: { path: { id } }, signal }),
  });
  const canReconcile = can("action:reconcile");
  return (
    <>
      <PageHeader title="Run details" description="Inspect execution, reconciliation results and recorded evidence." breadcrumbs={[{ label: "Runs", to: "/runs" }, { label: "Run details" }]} />
      <QueryBoundary query={query} endpoint="GET /v1/runs/{id}" label="Run">
        {(run) => (
          <>
            <div className="console-card mb-4 flex flex-wrap items-center gap-3">
              <RunStatusBadge run={run} />
              <span className="font-semibold">{run.goal}</span>
              <Link to={runPath(id, "mission")} className="underline">Open Mission Control</Link>
              <Link to={runPath(id, "context")} className="underline">Open Context Inspector</Link>
            </div>
            <div className="mb-4 space-y-3">
              <KeyValue items={[
                { label: "Mode", value: run.mode },
                { label: "Status reason", value: run.status_reason ?? undefined },
                { label: "Pending commands", value: String(run.pending_command_count) },
                { label: "Unresolved effects", value: String(run.unresolved_effect_count) },
              ]} />
              <TechnicalDetails label="Run ID, revision and timestamps">
                <KeyValue items={[
                  { label: "Run ID", value: id, mono: true },
                  { label: "Revision", value: String(run.revision) },
                  { label: "Event sequence", value: String(run.last_event_sequence) },
                  { label: "Projected", value: <Time value={run.projected_at} /> },
                  { label: "Created", value: <Time value={run.created_at} /> },
                  { label: "Updated", value: <Time value={run.updated_at} /> },
                  { label: "Finished", value: run.terminal_at ? <Time value={run.terminal_at} /> : "Not finished" },
                ]} />
              </TechnicalDetails>
            </div>
            <Tabs
              label="Run detail"
              items={[
                { id: "timeline", label: "Timeline", content: <TimelinePanel runId={id} /> },
                { id: "actions", label: "Actions and attempts", content: <ActionsPanel runId={id} canReconcile={canReconcile} /> },
                { id: "receipts", label: "Receipts", content: <ReceiptsAndErrors runId={id} canReconcile={canReconcile} mode="receipts" /> },
                { id: "errors", label: "Errors", content: <ReceiptsAndErrors runId={id} canReconcile={canReconcile} mode="errors" /> },
                { id: "commands", label: "Commands", content: <CommandsPanel runId={id} /> },
                { id: "comparison", label: "Shadow comparison", content: <ShadowComparisonPanel runId={id} /> },
                { id: "artifacts", label: "Artifacts", content: <ArtifactsPanel runId={id} /> },
                { id: "audit", label: "Audit", content: <AuditPanel runId={id} runCreatedAt={run.created_at} /> },
              ]}
            />
          </>
        )}
      </QueryBoundary>
    </>
  );
}

export default function RunsPage() {
  const { id } = useParams();
  return id ? <RunDetail id={id} /> : <RunList />;
}
