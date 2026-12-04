import type { ReactNode } from "react";
import { ArrowUpRight } from "lucide-react";
import { Link } from "react-router";
import { type ApiQueryResult, useApiQuery } from "../../api/hooks";
import { GatedL2, useL2Gated } from "../../components/GatedL2";
import { Skeleton } from "../../components/Skeleton";
import { runPath, toRecord } from "../runs/runModel";

/**
 * "Explore Financial Reconciliation": one path through the L1 Shadow product, through the real routes. Every step reads
 * the API and shows the record it found, or says why it cannot (not served, no permission, nothing registered yet).
 * Nothing here is invented, and nothing writes. L2 steps (activation, approval, execution) are not part of this path.
 */

const POLL_MS = 30000;
const RECONCILIATION = /reconcil|settlement/i;

const text = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);

interface Pickable { id: string; label: string; state?: string; matched: boolean }

/** The newest record whose name mentions reconciliation, else the newest record, and whether the name matched. */
function pick(items: unknown[], name: (r: Record<string, unknown>) => string | undefined, state: (r: Record<string, unknown>) => string | undefined): Pickable | undefined {
  const rows = items.flatMap((item) => {
    const r = toRecord(item);
    const id = text(r?.id);
    return r && id ? [{ id, label: name(r) ?? id, state: state(r), matched: RECONCILIATION.test(name(r) ?? "") }] : [];
  });
  return rows.find((r) => r.matched) ?? rows[0];
}

/** What a step shows when its query has no record. The wording follows the failure, never a guess. */
function missing<D>(q: ApiQueryResult<D>, none: string): string | undefined {
  if (q.isPending) return undefined;
  if (q.unavailable) return "Unavailable: the API does not serve this endpoint in this deployment.";
  if (q.isError) return q.displayError?.kind === "forbidden" ? "No permission to read this." : "Unknown: the request failed.";
  return none;
}

function Step({ n, title, why, to, linkText, q, children }: { n: number; title: string; why: string; to: string | undefined; linkText: string; q?: ApiQueryResult<unknown>; children: ReactNode }) {
  const loading = q?.isPending ?? false;
  return (
    <li className="console-card console-journey-card" data-journey-step={n}>
      <div className="mb-1 text-xs font-semibold text-muted">Step {n}</div>
      <h3 className="text-base font-semibold">{title}</h3>
      <p className="mt-1 text-sm text-muted" data-journey-why>{why}</p>
      <div className="mt-2 mb-2 text-sm font-medium">{loading ? <Skeleton className="h-4 w-40" /> : children}</div>
      {to ? <Link className="inline-flex min-h-8 items-center gap-1 underline" to={to}>{linkText}<ArrowUpRight aria-hidden="true" size={14} /></Link> : null}
    </li>
  );
}

export default function GuidedJourney() {
  const l2Gated = useL2Gated();
  const connectors = useApiQuery({ key: ["GET", "/v1/connectors", { overview: true }], fetcher: (c, signal) => c.GET("/v1/connectors", { params: { query: { limit: 50 } }, signal }), refetchInterval: POLL_MS });
  const contracts = useApiQuery({ key: ["GET", "/v1/contracts", { journey: true }], fetcher: (c, signal) => c.GET("/v1/contracts", { params: { query: { limit: 50 } }, signal }), refetchInterval: POLL_MS });
  const runs = useApiQuery({ key: ["GET", "/v1/runs", { journey: true }], fetcher: (c, signal) => c.GET("/v1/runs", { params: { query: { limit: 50 } }, signal }), refetchInterval: POLL_MS });
  const evals = useApiQuery({ key: ["GET", "/v1/eval-runs", { journey: true }], fetcher: (c, signal) => c.GET("/v1/eval-runs", { params: { query: { limit: 10 } }, signal }), refetchInterval: POLL_MS });

  const connector = connectors.data ? pick(connectors.data.items, (r) => text(r.name), (r) => text(r.effective_state) ?? text(r.lifecycle_state)) : undefined;
  const contract = contracts.data ? pick(contracts.data.items, (r) => text(r.name), () => undefined) : undefined;
  // The server lists runs newest first. The journey follows the newest Shadow run, never a live run.
  const run = runs.data?.items.flatMap((r) => (toRecord(r)?.mode === "shadow" && text(toRecord(r)?.id) ? [toRecord(r) as Record<string, unknown>] : []))[0];
  const runId = text(run?.id);
  const evaluation = evals.data ? pick(evals.data.items, (r) => text(r.kind), (r) => text(r.state)) : undefined;
  const audit = useApiQuery({
    key: ["GET", "/v1/audit", { journey: runId }],
    fetcher: (c, signal) => c.GET("/v1/audit", { params: { query: { run_id: runId as string, limit: 1 } }, signal }),
    enabled: runId !== undefined,
  });
  const auditNote = runId === undefined ? "Available once a Shadow run exists." : missing(audit, "") || (audit.data && audit.data.items.length > 0 ? "Decisions are recorded for this run." : "No audit event is recorded for this run yet.");

  return (
    <section aria-label="Explore Financial Reconciliation" className="console-card mb-6" data-testid="guided-journey">
      <h2 className="text-lg font-semibold">Explore Financial Reconciliation</h2>
      <p className="mt-1 text-sm text-muted">
        A read-only Shadow journey over synthetic data: from the connector to the audit trail. Each step shows what this workspace holds now.
        Shadow runs compare, they never write to a system of record.
      </p>
      <ol className="mt-4 grid gap-3 sm:grid-cols-2 lg:grid-cols-3 2xl:grid-cols-4" aria-label="Journey steps">
        <Step n={1} title="Forge Registry connector" why="Your existing system, connected read-only." to={connector ? `/connectors/${encodeURIComponent(connector.id)}` : "/connectors"} linkText={connector ? "Open the connector" : "Open Forge Registry"} q={connectors}>
          {connector ? <>{connector.label}, lifecycle <span className="mono">{connector.state ?? "UNKNOWN"}</span></> : missing(connectors, "No connector is registered yet.")}
        </Step>
        <Step n={2} title="Workflow Studio contract" why="The agreed rules the reconciliation must follow." to={contract ? `/workflows/${encodeURIComponent(contract.id)}` : "/workflows"} linkText={contract ? "Open the contract" : "Open Workflow Studio"} q={contracts}>
          {contract ? contract.label : missing(contracts, "No contract exists yet.")}
        </Step>
        <Step n={3} title="Run Explorer: latest Shadow run" why="Compare the legacy result with the RelayForge candidate, and see any discrepancy." to={runId ? runPath(runId) : "/runs"} linkText={runId ? "Open the run" : "Open Run Explorer"} q={runs}>
          {runId ? <span className="console-badge inline-flex rounded-full border px-2 text-xs">{text(run?.status) ?? "UNKNOWN"}</span> : missing(runs, "No Shadow run exists yet.")}
        </Step>
        <Step n={4} title="Mission Control" why="Watch what the run did, step by step." to={runId ? `${runPath(runId)}/mission` : undefined} linkText="Open Mission Control" q={runs}>
          {runId ? "Execution graph and durable timeline of the same run." : "Needs a Shadow run (step 3)."}
        </Step>
        <Step n={5} title="Context Inspector" why="See exactly which data and sources the run used." to={runId ? `${runPath(runId)}/context` : undefined} linkText="Open Context Inspector" q={runs}>
          {runId ? "What the run was given, with token figures marked estimated or unknown." : "Needs a Shadow run (step 3)."}
        </Step>
        <Step n={6} title="Evaluation Lab" why="Evidence that the candidate is accurate before anyone relies on it." to="/evaluations" linkText="Open Evaluation Lab" q={evals}>
          {evaluation ? <>Latest evaluation {evaluation.label}, state <span className="mono">{evaluation.state ?? "UNKNOWN"}</span></> : missing(evals, "No evaluation run is recorded yet.")}
        </Step>
        <Step n={7} title="Governance audit" why="The policy outcomes and decisions, recorded for review." to="/governance" linkText="Open Governance" q={runId ? audit : undefined}>
          {auditNote}
        </Step>
        <li className="rounded-md border border-dashed border-line p-3 text-sm text-muted" data-journey-step="next">
          <h3 className="text-base font-semibold text-fg">Not part of this release</h3>
          Activation, approval and governed execution belong to the L2 release and stay closed until the write gate is open.
          {l2Gated ? <GatedL2 /> : null}
        </li>
      </ol>
      <p className="mt-3 text-sm text-muted">Start a fresh demo with <code className="mono">scripts/demo/reset.sh --yes</code> then <code className="mono">scripts/demo/up.sh</code> on the host. The application has no global reset.</p>
    </section>
  );
}
