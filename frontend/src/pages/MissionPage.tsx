import { Link, useParams } from "react-router";
import { RequireSession } from "../auth/RequireSession";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadingState, NotFoundState } from "../components/PageState";
import { QueryError } from "../components/QueryError";
import { RunStatusBadge } from "../components/RunStatusBadge";
import { ConnectionStatus, type ConnectionState } from "../layout/ConnectionStatus";
import { type Run, useRun, UUID_RE } from "../features/runs";
import type { StopReason, StreamStatus } from "../features/runStream";
import { useRunEvents } from "../features/useRunEvents";

const STOP_TEXT: Record<StopReason, string> = {
  AUTH_EXPIRED: "Your session expired. Sign in again to resume the live view.",
  SESSION_REVOKED: "Your session was revoked. Sign in again to resume the live view.",
  PERMISSION_REVOKED: "Your permission to read this run was revoked.",
  UNAUTHORIZED: "You are signed out. Sign in again to resume the live view.",
  NOT_FOUND: "This run is no longer available.",
  UNKNOWN: "The live view stopped.",
};

function toConnection(status: StreamStatus): ConnectionState {
  switch (status) {
    case "live":
      return "connected";
    case "stopped":
      return "stale";
    default:
      return "reconnecting";
  }
}

function Timeline({ run }: { run: Run }) {
  const { data, status, stop, omittedThrough } = useRunEvents(run.id, run.last_event_sequence);
  return (
    <section aria-labelledby="timeline-h" className="mt-6">
      <h2 id="timeline-h" className="mb-2 text-base font-semibold">Live events</h2>
      <ConnectionStatus state={toConnection(status)} {...(data.lastEventAt ? { lastEventAt: data.lastEventAt } : {})} />
      {status === "stopped" && stop ? <p role="alert" className="mt-2">{STOP_TEXT[stop]}</p> : null}
      {status === "reconnecting" || status === "resnapshotting" ? (
        <p className="mt-2 text-xs text-muted">The live view is behind. Showing events up to sequence {data.lastSequence}.</p>
      ) : null}
      {omittedThrough !== null ? (
        <p className="mt-2 text-xs text-muted">Events up to sequence {omittedThrough} are not listed. The run summary above is from a newer snapshot.</p>
      ) : null}
      {data.events.length === 0 ? (
        <div className="mt-2">
          <EmptyState title="No new events" reason={`Listening after sequence ${run.last_event_sequence}. Earlier events are part of the run summary above.`} />
        </div>
      ) : (
        <ol className="mt-2 grid gap-1" data-testid="event-list">
          {data.events.map((e) => (
            <li key={e.event_id} className="rounded-md border border-line bg-surface px-3 py-2 text-sm">
              <span className="mono">#{e.sequence}</span> <span className="font-medium">{e.type}</span>{" "}
              <time dateTime={e.occurred_at} className="text-muted">{e.occurred_at}</time>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}

function Body({ id }: { id: string }) {
  const run = useRun(id);
  if (run.isPending) return <LoadingState label="Loading run" />;
  if (run.isError) return <QueryError error={run.error} onRetry={() => void run.refetch()} backTo={{ to: "/runs", label: "Back to Run Explorer" }} />;
  return (
    <>
      <div className="flex flex-wrap items-center gap-3">
        <RunStatusBadge status={run.data.status} />
        <span>{run.data.goal}</span>
        <Link to={`/runs/${id}`} className="underline">Run details</Link>
      </div>
      <p className="mt-1 text-xs text-muted">
        Snapshot projected at <time dateTime={run.data.projected_at}>{run.data.projected_at}</time>, last event sequence {run.data.last_event_sequence}.
      </p>
      <Timeline run={run.data} />
    </>
  );
}

export default function MissionPage() {
  const { id } = useParams();
  const crumbs = id ? [{ label: "Run Explorer", to: "/runs" }, { label: id, to: `/runs/${id}`, mono: true }, { label: "Mission Control" }] : [{ label: "Mission Control" }];
  return (
    <>
      <PageHeader crumbs={crumbs} title="Mission Control" />
      {id === undefined ? (
        <EmptyState title="No run selected" reason="Open a run from Run Explorer, then choose Open in Mission Control." />
      ) : !UUID_RE.test(id) ? (
        <NotFoundState backTo={<Link to="/runs" className="underline">Back to Run Explorer</Link>} />
      ) : (
        <RequireSession>
          <Body id={id} />
        </RequireSession>
      )}
    </>
  );
}
