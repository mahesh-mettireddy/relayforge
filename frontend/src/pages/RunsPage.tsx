import { useState } from "react";
import { Link } from "react-router";
import { RequireSession } from "../auth/RequireSession";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadingState } from "../components/PageState";
import { QueryError } from "../components/QueryError";
import { RunStatusBadge } from "../components/RunStatusBadge";
import { RUN_STATUSES, type RunStatus, useRuns } from "../features/runs";

function RunsTable() {
  const [status, setStatus] = useState<RunStatus | "">("");
  const [q, setQ] = useState("");
  const [applied, setApplied] = useState("");
  const runs = useRuns({ status: status || undefined, q: applied || undefined });
  const nextPageError = runs.isFetchNextPageError ? runs.error : null;
  const items = runs.data?.pages.flatMap((p) => p.items) ?? [];

  return (
    <>
      <form
        className="mb-4 flex flex-wrap items-end gap-3"
        onSubmit={(e) => {
          e.preventDefault();
          setApplied(q.trim());
        }}
      >
        <label className="grid gap-1 text-xs">
          Status
          <select value={status} onChange={(e) => setStatus(e.target.value as RunStatus | "")} className="min-h-8 rounded-md border border-line bg-surface px-2 text-sm">
            <option value="">Any</option>
            {RUN_STATUSES.map((s) => (
              <option key={s} value={s}>{s}</option>
            ))}
          </select>
        </label>
        <label className="grid gap-1 text-xs">
          Search
          <input type="search" value={q} onChange={(e) => setQ(e.target.value)} className="min-h-8 rounded-md border border-line bg-surface px-2 text-sm" />
        </label>
        <button type="submit" className="min-h-8 rounded-md border border-line px-3">Apply</button>
      </form>
      {runs.isPending ? (
        <LoadingState label="Loading runs" />
      ) : runs.isError ? (
        <QueryError error={runs.error} onRetry={() => void runs.refetch()} />
      ) : items.length === 0 ? (
        <EmptyState title="No runs" reason={status || applied ? "No run matches these filters." : "This workspace has no runs yet."} />
      ) : (
        <>
          <div className="overflow-x-auto rounded-md border border-line bg-surface">
            <table className="w-full text-left text-sm" data-testid="runs-table">
              <caption className="sr-only">Runs, newest first</caption>
              <thead>
                <tr className="border-b border-line">
                  <th scope="col" className="p-2">Run</th>
                  <th scope="col" className="p-2">Status</th>
                  <th scope="col" className="p-2">Mode</th>
                  <th scope="col" className="p-2">Goal</th>
                  <th scope="col" className="p-2">Created</th>
                  <th scope="col" className="p-2">Updated</th>
                </tr>
              </thead>
              <tbody>
                {items.map((r) => (
                  <tr key={r.id} className="border-b border-line last:border-0">
                    <th scope="row" className="mono p-2 font-normal">
                      <Link to={`/runs/${r.id}`} className="underline">{r.id}</Link>
                    </th>
                    <td className="p-2"><RunStatusBadge status={r.status} /></td>
                    <td className="p-2">{r.mode}</td>
                    <td className="max-w-md truncate p-2" title={r.goal}>{r.goal}</td>
                    <td className="p-2"><time dateTime={r.created_at}>{r.created_at}</time></td>
                    <td className="p-2"><time dateTime={r.updated_at}>{r.updated_at}</time></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p className="mt-2 text-xs text-muted">{items.length} runs loaded{runs.hasNextPage ? ", more available" : ", end of list"}.</p>
          {runs.hasNextPage ? (
            <button type="button" onClick={() => void runs.fetchNextPage()} disabled={runs.isFetchingNextPage} className="mt-2 min-h-8 rounded-md border border-line px-3">
              {runs.isFetchingNextPage ? "Loading" : "Load more"}
            </button>
          ) : null}
          {nextPageError ? <QueryError error={nextPageError} onRetry={() => void runs.fetchNextPage()} /> : null}
        </>
      )}
    </>
  );
}

export default function RunsPage() {
  return (
    <>
      <PageHeader crumbs={[{ label: "Run Explorer" }]} title="Run Explorer" />
      <RequireSession>
        <RunsTable />
      </RequireSession>
    </>
  );
}
