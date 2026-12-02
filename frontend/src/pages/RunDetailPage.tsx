import { Link, useParams } from "react-router";
import { RequireSession } from "../auth/RequireSession";
import { PageHeader } from "../components/PageHeader";
import { EmptyState, LoadingState, NotFoundState } from "../components/PageState";
import { QueryError } from "../components/QueryError";
import { RunStatusBadge } from "../components/RunStatusBadge";
import { type Run, useRun, useRunCommands, UUID_RE } from "../features/runs";

const Field = ({ label, children }: { label: string; children: React.ReactNode }) => (
  <>
    <dt className="font-medium">{label}</dt>
    <dd className="text-muted">{children}</dd>
  </>
);

const Time = ({ value, none }: { value: string | null; none: string }) => (value ? <time dateTime={value}>{value}</time> : <span>{none}</span>);

function Commands({ id }: { id: string }) {
  const commands = useRunCommands(id);
  return (
    <section aria-labelledby="commands-h" className="mt-6">
      <h2 id="commands-h" className="mb-2 text-base font-semibold">Commands</h2>
      {commands.isPending ? (
        <LoadingState label="Loading commands" />
      ) : commands.isError ? (
        <QueryError error={commands.error} onRetry={() => void commands.refetch()} />
      ) : commands.data.items.length === 0 ? (
        <EmptyState title="No commands" reason="No steering command was sent to this run." />
      ) : (
        <div className="overflow-x-auto rounded-md border border-line bg-surface">
          <table className="w-full text-left text-sm">
            <caption className="sr-only">Commands sent to this run</caption>
            <thead>
              <tr className="border-b border-line">
                <th scope="col" className="p-2">Sequence</th>
                <th scope="col" className="p-2">Type</th>
                <th scope="col" className="p-2">State</th>
                <th scope="col" className="p-2">Reject reason</th>
                <th scope="col" className="p-2">Created</th>
              </tr>
            </thead>
            <tbody>
              {commands.data.items.map((c) => (
                <tr key={c.command_id} className="border-b border-line last:border-0">
                  <td className="mono p-2">{c.command_seq}</td>
                  <td className="p-2">{c.type}</td>
                  <td className="p-2">{c.state}</td>
                  <td className="p-2">{c.reject_reason_code ?? "None"}</td>
                  <td className="p-2"><time dateTime={c.created_at}>{c.created_at}</time></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

function RunDetail({ run }: { run: Run }) {
  return (
    <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <RunStatusBadge status={run.status} />
        <Link to={`/runs/${run.id}/mission`} className="underline">Open in Mission Control</Link>
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1 text-sm" data-testid="run-fields">
        <Field label="Goal">{run.goal}</Field>
        <Field label="Mode">{run.mode}</Field>
        <Field label="Status reason">{run.status_reason ?? "None"}</Field>
        <Field label="Pause requested">{run.pause_requested ? `Yes${run.pause_reason ? `: ${run.pause_reason}` : ""}` : "No"}</Field>
        <Field label="Contract revision"><span className="mono">{run.contract_revision_id}</span></Field>
        <Field label="Plan revision">{run.current_plan_revision ?? "No plan yet"}</Field>
        <Field label="Goal revision">{run.goal_revision}</Field>
        <Field label="Pending commands">{run.pending_command_count}</Field>
        <Field label="Unresolved effects">{run.unresolved_effect_count}</Field>
        <Field label="Last event sequence">{run.last_event_sequence}</Field>
        <Field label="Revision">{run.revision}</Field>
        <Field label="Created"><Time value={run.created_at} none="Unknown" /></Field>
        <Field label="Updated"><Time value={run.updated_at} none="Unknown" /></Field>
        <Field label="Finished"><Time value={run.terminal_at} none="Not finished" /></Field>
        <Field label="Projected at"><Time value={run.projected_at} none="Unknown" /></Field>
      </dl>
      <section aria-labelledby="budgets-h" className="mt-6">
        <h2 id="budgets-h" className="mb-2 text-base font-semibold">Budgets</h2>
        {run.budgets.length === 0 ? (
          <EmptyState title="No budgets" reason="No budget is set for this run." />
        ) : (
          <div className="overflow-x-auto rounded-md border border-line bg-surface">
            <table className="w-full text-left text-sm">
              <caption className="sr-only">Run budgets</caption>
              <thead>
                <tr className="border-b border-line">
                  <th scope="col" className="p-2">Kind</th>
                  <th scope="col" className="p-2">Limit</th>
                  <th scope="col" className="p-2">Reserved</th>
                  <th scope="col" className="p-2">Consumed</th>
                  <th scope="col" className="p-2">Unknown usage charged</th>
                  <th scope="col" className="p-2">Currency</th>
                </tr>
              </thead>
              <tbody>
                {run.budgets.map((b) => (
                  <tr key={b.kind} className="border-b border-line last:border-0">
                    <th scope="row" className="p-2 font-normal">{b.kind}</th>
                    <td className="mono p-2">{b.limit}</td>
                    <td className="mono p-2">{b.reserved}</td>
                    <td className="mono p-2">{b.consumed}</td>
                    <td className="mono p-2">{b.unknown_usage_charged}</td>
                    <td className="p-2">{b.currency ?? "None"}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
      <Commands id={run.id} />
    </>
  );
}

function Body({ id }: { id: string }) {
  const run = useRun(id);
  if (run.isPending) return <LoadingState label="Loading run" />;
  if (run.isError) return <QueryError error={run.error} onRetry={() => void run.refetch()} backTo={{ to: "/runs", label: "Back to Run Explorer" }} />;
  return <RunDetail run={run.data} />;
}

export default function RunDetailPage() {
  const { id = "" } = useParams();
  const valid = UUID_RE.test(id);
  return (
    <>
      <PageHeader crumbs={[{ label: "Run Explorer", to: "/runs" }, { label: id, mono: true }]} title="Run" />
      {valid ? (
        <RequireSession>
          <Body id={id} />
        </RequireSession>
      ) : (
        <NotFoundState backTo={<Link to="/runs" className="underline">Back to Run Explorer</Link>} />
      )}
    </>
  );
}
