import { Link } from "react-router";
import { useApiQuery } from "../../api/hooks";
import { PageHeader } from "../../components/PageHeader";
import { QueryBoundary, RunStatusBadge, runPath, Time } from "./runModel";

/** Entry for a run-scoped page opened without a run ID. It lists real runs from GET /v1/runs and invents nothing. */
export function RunPicker({ title, description, target }: { title: string; description: string; target: "mission" | "context" }) {
  const query = useApiQuery({
    key: ["GET", "/v1/runs", { picker: true }],
    fetcher: (client, signal) => client.GET("/v1/runs", { params: { query: { limit: 20 } }, signal }),
  });
  return (
    <>
      <PageHeader title={title} description={description} />
      <h2 className="mb-2 text-base font-semibold">Choose a run</h2>
      <QueryBoundary query={query} endpoint="GET /v1/runs" label="Runs">
        {(page) =>
          page.items.length === 0 ? (
            <p role="status" className="text-muted">
              There are no runs in this workspace yet.
            </p>
          ) : (
            <ul className="grid gap-2" aria-label="Runs">
              {page.items.map((r) => (
                <li key={r.id} className="flex flex-wrap items-center gap-3 rounded-md border border-line p-2">
                  <Link to={runPath(r.id, target)} className="mono underline">
                    {r.id}
                  </Link>
                  <RunStatusBadge run={r} />
                  <span className="text-sm text-muted">
                    created <Time value={r.created_at} />
                  </span>
                </li>
              ))}
            </ul>
          )
        }
      </QueryBoundary>
    </>
  );
}
