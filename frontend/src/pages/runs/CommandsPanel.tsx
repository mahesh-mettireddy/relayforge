import { useApiQuery } from "../../api/hooks";
import { type Command, QueryBoundary, Time } from "./runModel";

export function commandsKey(runId: string) {
  return ["GET", "/v1/runs/{id}/commands", { id: runId }] as const;
}

/**
 * Delivery acknowledgement and application are different facts (UI-55). PERSISTED means the server stored the
 * command. DELIVERED means the workflow received it. Only APPLIED means it took effect.
 */
export function commandPhase(c: Pick<Command, "state" | "delivery">): { label: string; applied: boolean; pending: boolean } {
  switch (c.state) {
    case "APPLIED":
      return { label: "Applied", applied: true, pending: false };
    case "REJECTED":
      return { label: "Rejected", applied: false, pending: false };
    case "DELIVERED":
      return { label: "Delivered, not applied yet", applied: false, pending: true };
    default:
      return { label: c.delivery === "DELIVERED" ? "Delivered, not applied yet" : "Acknowledged and stored, not delivered or applied yet", applied: false, pending: true };
  }
}

export function CommandRow({ c }: { c: Command }) {
  const p = commandPhase(c);
  return (
    <li className="rounded-md border border-line p-2 text-sm" data-command-state={c.state}>
      <span className="font-medium">{c.type}</span> <span className="text-muted">#{c.command_seq}</span>
      <div>
        <span className={p.applied ? "text-success" : p.pending ? "text-waiting" : "text-danger"}>{p.label}</span>
        {c.reject_reason_code ? `, reason ${c.reject_reason_code}` : ""}
      </div>
      <div className="text-xs text-muted">
        Stored <Time value={c.created_at} />, delivered <Time value={c.delivered_at} />, resolved <Time value={c.resolved_at} />
      </div>
    </li>
  );
}

export function CommandsPanel({ runId, refetchMs = 5000 }: { runId: string; refetchMs?: number }) {
  const query = useApiQuery({
    key: commandsKey(runId),
    fetcher: (client, signal) => client.GET("/v1/runs/{id}/commands", { params: { path: { id: runId }, query: { limit: 50 } }, signal }),
    refetchInterval: refetchMs,
  });
  return (
    <QueryBoundary query={query} endpoint="GET /v1/runs/{id}/commands" label="Commands">
      {(page) =>
        page.items.length === 0 ? (
          <p role="status" className="text-muted">
            No commands have been sent to this run.
          </p>
        ) : (
          <ul className="grid gap-2" aria-label="Commands">
            {page.items.map((c) => (
              <CommandRow key={c.command_id} c={c} />
            ))}
          </ul>
        )
      }
    </QueryBoundary>
  );
}
