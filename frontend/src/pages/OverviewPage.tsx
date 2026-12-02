import { Link } from "react-router";
import { RequireSession } from "../auth/RequireSession";
import { MetricValue } from "../components/MetricValue";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadingState } from "../components/PageState";
import { QueryError } from "../components/QueryError";
import { RunStatusBadge } from "../components/RunStatusBadge";
import { isTerminal, useReadiness, useRuns } from "../features/runs";

const OVERVIEW_RUNS = 50;

function Card({ title, children, testId }: { title: string; children: React.ReactNode; testId?: string }) {
  return (
    <section data-testid={testId} className="rounded-md border border-line bg-surface p-4">
      <h2 className="mb-2 text-base font-semibold">{title}</h2>
      {children}
    </section>
  );
}

function NotConnectedCard({ title, source }: { title: string; source: string }) {
  return (
    <Card title={title} testId="not-connected-card">
      <p className="text-muted">Not yet connected. The backend has no implementation of <span className="mono">{source}</span>, so nothing is shown.</p>
    </Card>
  );
}

function Readiness() {
  const ready = useReadiness();
  return (
    <Card title="Runtime readiness">
      {ready.isPending ? (
        <p className="text-muted">Checking</p>
      ) : ready.isError ? (
        <p>Unknown: the readiness check did not return ready ({ready.error instanceof Error ? ready.error.message : "failed"}).</p>
      ) : (
        <p data-testid="readiness">{ready.data === "ready" ? "Ready" : "Not ready"}</p>
      )}
    </Card>
  );
}

function Runs() {
  const runs = useRuns({ limit: OVERVIEW_RUNS });
  if (runs.isPending) return <LoadingState label="Loading runs" />;
  if (runs.isError) return <QueryError error={runs.error} onRetry={() => void runs.refetch()} />;
  const items = runs.data.pages[0]?.items ?? [];
  const more = (runs.data.pages[0]?.next_cursor ?? null) !== null;
  if (items.length === 0) {
    return <EmptyState title="No runs yet" reason="This workspace has no runs. Runs created through the API appear here." />;
  }
  const active = items.filter((r) => !isTerminal(r.status)).length;
  const asOf = new Date(runs.dataUpdatedAt).toISOString();
  const window = `${items.length} most recent runs${more ? " (older runs not loaded)" : ""}`;
  return (
    <>
      <Card title="Active runs" testId="active-runs">
        <MetricValue metric={{ kind: "value", value: active, window, sampleSize: items.length, asOf }} />
      </Card>
      <Card title="Recent runs">
        <ul className="grid gap-2" data-testid="recent-runs">
          {items.slice(0, 5).map((r) => (
            <li key={r.id} className="flex flex-wrap items-center gap-2">
              <RunStatusBadge status={r.status} />
              <Link to={`/runs/${r.id}`} className="mono underline">{r.id}</Link>
              <span className="truncate text-muted">{r.goal}</span>
            </li>
          ))}
        </ul>
      </Card>
    </>
  );
}

export default function OverviewPage() {
  return (
    <>
      <PageHeader crumbs={[{ label: "Overview" }]} title="Overview" />
      <div className="grid gap-4 md:grid-cols-2">
        <Readiness />
        <RequireSession>
          <Runs />
        </RequireSession>
        <NotConnectedCard title="Pending approvals" source="GET /v1/approvals" />
        <NotConnectedCard title="Connector health" source="GET /v1/connectors" />
      </div>
    </>
  );
}
