import type { ColumnDef } from "@tanstack/react-table";
import type { ReactNode } from "react";
import { Link, useNavigate } from "react-router";
import { type ApiQueryResult, useApiQuery } from "../../api/hooks";
import { DataTable } from "../../components/DataTable";
import { PageHeader } from "../../components/PageHeader";
import { Skeleton } from "../../components/Skeleton";
import { UnavailableState } from "../../components/UnavailableState";
import GuidedJourney from "./GuidedJourney";
import { QueryBoundary, type Run, RunStatusBadge, runPath, Time, toArray, toRecord } from "../runs/runModel";

/** Overview polls because no tenant-wide event stream exists (OI-UI-03). */
const POLL_MS = 30000;

type Fetched = { items: unknown[]; next_cursor: string | null };

/** "12" for a complete page, "25+" when more exist. Never a guess. */
function countOf(p: Fetched): string {
  return `${p.items.length}${p.next_cursor ? "+" : ""}`;
}

function tileValue<D>(q: ApiQueryResult<D>, render: (d: D) => ReactNode): ReactNode {
  if (q.isPending) return <Skeleton className="h-6 w-16" />;
  if (q.unavailable) return <span className="text-muted">UNAVAILABLE</span>;
  if (q.isError) return <span className="text-muted">{q.displayError?.kind === "forbidden" ? "No permission" : "UNKNOWN"}</span>;
  return render(q.data);
}

function Tile({ to, label, children }: { to: string; label: string; children: ReactNode }) {
  return (
    <Link to={to} className="block rounded-md border border-line bg-surface p-3 hover:bg-raised">
      <div className="text-sm text-muted">{label}</div>
      <div className="mt-1 text-xl font-semibold">{children}</div>
    </Link>
  );
}

const scalar = (v: unknown): string | undefined => (typeof v === "string" ? v : typeof v === "number" || typeof v === "boolean" ? String(v) : undefined);

interface MetricRow {
  name: string;
  state: string;
  value: string | undefined;
  unit: string | undefined;
}

function parseMetrics(v: unknown): MetricRow[] {
  return (toArray(v) ?? []).flatMap((m) => {
    const r = toRecord(m);
    const name = scalar(r?.name);
    if (!r || !name) return [];
    const state = scalar(r.state) ?? "UNKNOWN";
    return [{ name, state, value: state === "MEASURED" ? scalar(r.value) : undefined, unit: scalar(r.unit) }];
  });
}

/** Flattens one level of an unspecified object into scalar rows. Nested objects are never printed whole. */
function flatten(v: unknown): { key: string; value: string }[] {
  const r = toRecord(v);
  if (!r) return [];
  return Object.entries(r).flatMap(([k, val]) => {
    const s = scalar(val);
    if (s !== undefined) return [{ key: k, value: s }];
    const inner = toRecord(val);
    const state = scalar(inner?.state) ?? scalar(inner?.status);
    return state ? [{ key: k, value: state }] : [];
  });
}

function OperationsPanel({ q }: { q: ApiQueryResult<unknown> }) {
  return (
    <QueryBoundary query={q} endpoint="GET /v1/operations" label="Operations">
      {(raw) => {
        const ops = toRecord(raw) ?? {};
        const window = scalar(ops.window);
        const samples = typeof ops.sample_count === "number" ? ops.sample_count : undefined;
        const fresh = flatten(ops.freshness);
        const asOf = fresh.find((f) => /as_of|at|time/i.test(f.key))?.value;
        const metrics = parseMetrics(ops.metrics);
        const groups: [string, unknown][] = [
          ["Queues", ops.queues],
          ["Circuit states", ops.circuit_states],
          ["Recovery", ops.recovery_status],
        ];
        return (
          <div>
            <p className="mb-2 text-sm text-muted">
              Window {window ?? "UNKNOWN"}, sample size {samples === undefined ? "UNKNOWN" : samples}, as of {asOf ? <time dateTime={asOf}>{asOf}</time> : "UNKNOWN"}
            </p>
            {metrics.length === 0 ? (
              <p role="status" className="text-muted">No metrics were reported for this window. This is no data, not zero.</p>
            ) : (
              <ul className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" aria-label="Measured metrics">
                {metrics.map((m) => (
                  <li key={m.name} className="rounded-md border border-line p-2" data-metric-state={m.state}>
                    <div className="text-sm text-muted">{m.name}</div>
                    {m.value !== undefined ? (
                      <div className="mono text-lg">{m.value}{m.unit ? ` ${m.unit}` : ""}</div>
                    ) : (
                      <div className="text-lg text-muted italic">{m.state === "UNAVAILABLE" ? "Unavailable" : "Unknown"}</div>
                    )}
                  </li>
                ))}
              </ul>
            )}
            <div className="mt-3 grid gap-3 sm:grid-cols-3">
              {groups.map(([title, v]) => {
                const rows = flatten(v);
                return (
                  <div key={title}>
                    <h3 className="text-sm font-semibold">{title}</h3>
                    {rows.length === 0 ? <p className="text-sm text-muted">UNKNOWN</p> : <ul className="text-sm">{rows.map((r) => <li key={r.key}>{r.key}: <span className="mono">{r.value}</span></li>)}</ul>}
                  </div>
                );
              })}
            </div>
          </div>
        );
      }}
    </QueryBoundary>
  );
}

const runColumns: ColumnDef<Run, unknown>[] = [
  { id: "id", header: "Run", accessorFn: (r) => r.id, cell: ({ row }) => <Link className="mono underline" to={runPath(row.original.id)}>{row.original.id}</Link> },
  { id: "status", header: "Status", accessorFn: (r) => r.status, cell: ({ row }) => <RunStatusBadge run={row.original} /> },
  { id: "updated", header: "Updated", accessorFn: (r) => r.updated_at, cell: ({ row }) => <Time value={row.original.updated_at} /> },
];

const poll = { refetchInterval: POLL_MS } as const;

export default function OverviewPage() {
  const navigate = useNavigate();
  const ops = useApiQuery({ key: ["GET", "/v1/operations"], fetcher: (c, signal) => c.GET("/v1/operations", { params: { query: {} }, signal }), ...poll });
  const recent = useApiQuery({ key: ["GET", "/v1/runs", { overview: "recent" }], fetcher: (c, signal) => c.GET("/v1/runs", { params: { query: { limit: 10 } }, signal }), ...poll });
  const active = useApiQuery({ key: ["GET", "/v1/runs", { overview: "active" }], fetcher: (c, signal) => c.GET("/v1/runs", { params: { query: { limit: 25, status: "EXECUTING" } }, signal }), ...poll });
  const queued = useApiQuery({ key: ["GET", "/v1/runs", { overview: "queued" }], fetcher: (c, signal) => c.GET("/v1/runs", { params: { query: { limit: 25, status: "QUEUED" } }, signal }), ...poll });
  const approvals = useApiQuery({ key: ["GET", "/v1/approvals", { overview: "pending" }], fetcher: (c, signal) => c.GET("/v1/approvals", { params: { query: { limit: 10, status: "PENDING" } }, signal }), ...poll });
  const connectors = useApiQuery({ key: ["GET", "/v1/connectors", { overview: true }], fetcher: (c, signal) => c.GET("/v1/connectors", { params: { query: { limit: 50 } }, signal }), ...poll });

  const all = [ops, recent, active, queued, approvals, connectors];
  const refresh = () => all.forEach((q) => void q.refetch());
  const updated = Math.max(0, ...all.map((q) => q.dataUpdatedAt));

  const connectorStates = (p: Fetched) => p.items.map((c) => scalar(toRecord(c)?.lifecycle_state)).filter((s): s is string => s !== undefined);
  const warnings: string[] = [];
  if (connectors.data) {
    const states = connectorStates(connectors.data);
    if (states.length > 0 && !states.includes("VALIDATED") && !states.includes("SHADOW_READY")) warnings.push("No validated connector. Runs cannot use a connector until one is validated.");
  }
  const noConnectors = connectors.data?.items.length === 0;
  const noRuns = recent.data?.items.length === 0;

  return (
    <>
      <PageHeader
        title="Overview"
        description="Runtime health and recent activity. This page polls the API and does not stream."
        actions={
          <button type="button" onClick={refresh} className="min-h-8 rounded-md border border-line px-3">
            Refresh
          </button>
        }
      />
      <section aria-label="What RelayForge does" className="mb-4" data-testid="hero">
        <p className="text-xl font-semibold md:text-2xl">Keep your systems. Add intelligence. Retain control.</p>
        <p className="mt-1 text-sm text-muted">RelayForge runs beside your existing process in shadow mode, compares its answer with yours, and shows every difference with its evidence before anything is allowed to change.</p>
      </section>

      <GuidedJourney />

      <p className="mb-4 text-sm text-muted">
        Data age: {updated > 0 ? <>last updated <time dateTime={new Date(updated).toISOString()}>{new Date(updated).toISOString()}</time>, refreshed every {POLL_MS / 1000} seconds</> : "UNKNOWN, nothing has loaded yet"}
      </p>

      <div className="mb-6 grid grid-cols-2 gap-3 lg:grid-cols-5" aria-label="Summary">
        <Tile to="/operations" label="Runtime health">
          {tileValue(ops, (raw) => {
            const states = flatten(toRecord(raw)?.circuit_states);
            if (states.length === 0) return <span className="text-muted">UNKNOWN</span>;
            const open = states.filter((s) => s.value.toUpperCase() === "OPEN").length;
            return open === 0 ? "No open circuits" : `${open} of ${states.length} circuits open`;
          })}
        </Tile>
        <Tile to="/runs" label="Active runs">{tileValue(active, countOf)}</Tile>
        <Tile to="/runs" label="Queued runs">{tileValue(queued, countOf)}</Tile>
        <Tile to="/approvals" label="Pending approvals">{tileValue(approvals, countOf)}</Tile>
        <Tile to="/connectors" label="Connectors">
          {tileValue(connectors, (p) => {
            const states = connectorStates(p);
            return states.length === 0 && p.items.length > 0 ? `${countOf(p)}, health UNKNOWN` : `${countOf(p)}, ${states.filter((s) => s === "VALIDATED" || s === "SHADOW_READY").length} validated`;
          })}
        </Tile>
      </div>

      {warnings.length > 0 ? (
        <ul aria-label="Readiness warnings" className="mb-4 grid gap-1">
          {warnings.map((w) => (
            <li key={w} role="status" className="rounded-md border border-waiting p-2 text-sm">{w}</li>
          ))}
        </ul>
      ) : null}

      {noConnectors || noRuns ? (
        <section aria-label="Quick start" className="mb-6 rounded-md border border-line bg-surface p-4">
          <h2 className="text-base font-semibold">Quick start</h2>
          <ul className="mt-2 list-disc pl-5 text-sm">
            {noConnectors ? <li><Link className="inline-flex min-h-6 items-center underline" to="/connectors">Register and validate a connector</Link></li> : null}
            {noRuns ? <li><Link className="inline-flex min-h-6 items-center underline" to="/workflows">Publish a contract and start a run</Link></li> : null}
          </ul>
        </section>
      ) : null}

      <section aria-label="Runtime metrics" className="mb-6">
        <h2 className="mb-2 text-base font-semibold">Runtime metrics</h2>
        <OperationsPanel q={ops} />
      </section>

      <section aria-label="Recent runs" className="mb-6">
        <h2 className="mb-2 text-base font-semibold">Recent runs</h2>
        <QueryBoundary query={recent} endpoint="GET /v1/runs" label="Recent runs">
          {(p) => <DataTable columns={runColumns} data={p.items} caption="Recent runs" getRowId={(r) => r.id} onRowActivate={(r) => void navigate(runPath(r.id))} emptyTitle="No runs yet" emptyReason="This workspace has no runs." />}
        </QueryBoundary>
      </section>

      <section aria-label="Pending approvals" className="mb-6">
        <h2 className="mb-2 text-base font-semibold">Pending approvals</h2>
        <QueryBoundary query={approvals} endpoint="GET /v1/approvals" label="Pending approvals">
          {(p) =>
            p.items.length === 0 ? (
              <p role="status" className="text-muted">No approvals are pending.</p>
            ) : (
              <ul className="grid gap-1 text-sm">
                {p.items.map((a) => (
                  <li key={a.id}>
                    <Link className="mono underline" to={`/approvals/${encodeURIComponent(a.id)}`}>{a.id}</Link>{" "}
                    {a.review.operation} on {a.review.destination}, expires <Time value={a.expires_at} />
                  </li>
                ))}
              </ul>
            )
          }
        </QueryBoundary>
      </section>

      <section aria-label="Connector health" className="mb-6">
        <h2 className="mb-2 text-base font-semibold">Connectors</h2>
        <QueryBoundary query={connectors} endpoint="GET /v1/connectors" label="Connectors">
          {(p) =>
            p.items.length === 0 ? (
              <p role="status" className="text-muted">No connectors are registered.</p>
            ) : (
              <ul className="grid gap-1 text-sm">
                {p.items.map((c, i) => {
                  const r = toRecord(c);
                  const id = scalar(r?.id);
                  return (
                    <li key={id ?? i}>
                      {scalar(r?.display_name) ?? scalar(r?.name) ?? id ?? "UNKNOWN"}: <span className="mono">{scalar(r?.lifecycle_state) ?? "UNKNOWN"}</span>
                      {scalar(r?.health) ? `, health ${scalar(r?.health)}` : ", health UNKNOWN"}
                    </li>
                  );
                })}
              </ul>
            )
          }
        </QueryBoundary>
      </section>
      {ops.unavailable && recent.unavailable ? <UnavailableState title="Backend unavailable" endpoint="GET /v1/operations, GET /v1/runs" /> : null}
    </>
  );
}
