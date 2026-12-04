import { useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { useApiQuery } from "../../api/hooks";
import { unwrap } from "../../api/errors";
import { scopedKey } from "../../api/queryKeys";
import { KeyValue } from "../../components/KeyValue";
import { PageHeader } from "../../components/PageHeader";
import { StatusBadge } from "../../components/StatusBadge";
import { Tabs } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import type { StreamState } from "../../sse/runStream";
import { useRunStream } from "../../sse/useRunStream";
import { scalar } from "../context/contextModel";
import { commandPhase, CommandRow, commandsKey } from "../runs/CommandsPanel";
import { RunPicker } from "../runs/RunPicker";
import { ActionDetail, ActionsPanel, ArtifactsPanel } from "../runs/RunPanels";
import { ShadowComparisonPanel } from "../runs/ShadowComparisonPanel";
import { type ActionView, type Command, type CommandType, isUncertain, QueryBoundary, type Run, RunStatusBadge, runPath, Time, toRecord, type RunEvent } from "../runs/runModel";
import { ApprovalDrawer } from "./ApprovalDrawer";
import { MissionGraph, MissionList } from "./MissionGraph";
import { applyEvent, buildGraph, buildTimeline, REFRESH_EVENTS } from "./missionModel";
import { SteeringPanel } from "./SteeringPanel";

const runKey = (id: string) => ["GET", "/v1/runs/{id}", { id }] as const;
const graphActionsKey = (id: string) => ["GET", "/v1/runs/{id}/actions", { id, view: "graph" }] as const;

const STREAM_TEXT: Record<StreamState, string> = {
  idle: "Not connected",
  snapshot: "Loading snapshot",
  connecting: "Connecting",
  connected: "Connected",
  reconnecting: "Reconnecting",
  stale: "Stale, disconnected",
  closed: "Closed",
};

function prefersList(): boolean {
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches || !window.matchMedia("(min-width: 768px)").matches;
}

type Ack = Command;

function Mission({ runId, run }: { runId: string; run: Run }) {
  const { client, scope, status: sessionStatus, can } = useSession();
  const qc = useQueryClient();
  const [events, dispatch] = useReducer(applyEvent, [] as readonly RunEvent[]);
  const [stream, setStream] = useState<StreamState>("idle");
  const [closeReason, setCloseReason] = useState<string | undefined>();
  const [lastEventAt, setLastEventAt] = useState<string | undefined>();
  const [resynced, setResynced] = useState(false);
  const [view, setView] = useState<"graph" | "list">(() => (prefersList() ? "list" : "graph"));
  const [params, setParams] = useSearchParams();
  const selectedId = params.get("node") ?? undefined;
  const [drawerAction, setDrawerAction] = useState<string | undefined>();
  const [acks, setAcks] = useState<Ack[]>([]);
  const [announcement, setAnnouncement] = useState("");
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const snapshots = useRef(0);

  const refresh = useCallback(() => {
    if (!scope) return;
    if (timer.current) return;
    timer.current = setTimeout(() => {
      timer.current = undefined;
      void qc.invalidateQueries({ queryKey: scopedKey(scope, ...runKey(runId)) });
      void qc.invalidateQueries({ queryKey: scopedKey(scope, "GET", "/v1/runs/{id}/actions", { id: runId }) });
      void qc.invalidateQueries({ queryKey: scopedKey(scope, ...commandsKey(runId)) });
    }, 250);
  }, [qc, scope, runId]);
  useEffect(() => () => clearTimeout(timer.current), []);

  const eventsUrl = useMemo(() => new URL(`/v1/runs/${encodeURIComponent(runId)}/events`, window.location.href).toString(), [runId]);
  useRunStream({
    runId: sessionStatus === "authenticated" ? runId : undefined,
    eventsUrl,
    fetchSnapshot: async (signal) => {
      const r = unwrap(await client.GET("/v1/runs/{id}", { params: { path: { id: runId } }, signal }));
      return { lastEventSequence: r.last_event_sequence, projectedAt: r.projected_at, run: r };
    },
    onSnapshot: (s) => {
      if (scope) qc.setQueryData(scopedKey(scope, ...runKey(runId)), s.run);
      snapshots.current += 1;
      if (snapshots.current > 1) setResynced(true);
    },
    onEvent: (e) => {
      dispatch(e);
      setLastEventAt(e.occurred_at);
      if (REFRESH_EVENTS.has(e.type)) refresh();
    },
    onState: (state, info) => {
      setStream(state);
      setCloseReason(state === "closed" ? info.reason : undefined);
    },
  });

  const actionsQ = useApiQuery({
    key: graphActionsKey(runId),
    fetcher: (c, signal) => c.GET("/v1/runs/{id}/actions", { params: { path: { id: runId }, query: { limit: 50 } }, signal }),
    refetchInterval: 15000,
  });
  const commandsQ = useApiQuery({
    key: commandsKey(runId),
    fetcher: (c, signal) => c.GET("/v1/runs/{id}/commands", { params: { path: { id: runId }, query: { limit: 50 } }, signal }),
    refetchInterval: 5000,
  });

  const actions: readonly ActionView[] = useMemo(() => actionsQ.data?.items ?? [], [actionsQ.data]);
  const { nodes, edges } = useMemo(() => buildGraph(run, actions, events), [run, actions, events]);
  const timeline = useMemo(() => buildTimeline(actions, events), [actions, events]);
  const selected = nodes.find((n) => n.id === selectedId);
  const selectedAction = selected?.actionId ? actions.find((a) => a.id === selected.actionId) : undefined;

  // The server list wins over a local acknowledgement. An acknowledgement is only a stored command.
  const serverCommands = commandsQ.data?.items ?? [];
  const merged: Command[] = [...serverCommands, ...acks.filter((a) => !serverCommands.some((s) => s.command_id === a.command_id))].sort((a, b) => b.command_seq - a.command_seq);
  const pending = merged.filter((c) => commandPhase(c).pending);
  const pendingTypes = new Set<CommandType>(pending.map((c) => c.type));
  const controlRevision = Math.max(run.revision, ...events.map((e) => e.control_revision));
  const clarificationId = [...events].reverse().map((e) => (e.type === "clarification.requested" ? scalar(toRecord(e.data)?.clarification_id) : undefined)).find(Boolean);

  const uncertain = actions.filter(isUncertain);
  const awaiting = actions.filter((a) => a.status.toUpperCase().includes("AWAITING_APPROVAL"));

  // Polite, rate limited announcement of status changes (UI-68).
  useEffect(() => {
    const t = setTimeout(() => setAnnouncement(`Run status: ${run.status}${awaiting.length > 0 ? `. ${awaiting.length} approval(s) needed` : ""}${uncertain.length > 0 ? ". Outcome unknown for an action" : ""}`), 1000);
    return () => clearTimeout(t);
  }, [run.status, awaiting.length, uncertain.length]);

  const select = useCallback(
    (id: string) =>
      setParams(
        (p) => {
          const n = new URLSearchParams(p);
          n.set("node", id);
          return n;
        },
        { replace: true },
      ),
    [setParams],
  );
  const clear = () =>
    setParams(
      (p) => {
        const n = new URLSearchParams(p);
        n.delete("node");
        return n;
      },
      { replace: true },
    );

  const disconnected = stream === "stale" || stream === "reconnecting" || stream === "closed";
  const lastSeen = lastEventAt ?? undefined;
  const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  return (
    <>
      <PageHeader
        title="Mission Control"
        description="Execution snapshot, connection status and recorded evidence."
        breadcrumbs={[{ label: "Runs", to: "/runs" }, { label: "Run details", to: runPath(runId) }, { label: "Mission Control" }]}
      />
      <div aria-live="polite" role="status" className="sr-only" data-testid="live-region">{announcement}</div>
      <div className="console-card mb-4 flex flex-wrap items-center gap-3" data-testid="mission-header">
        <RunStatusBadge run={run} />
        <span className="text-sm">rev {run.revision}</span>
        <span className="text-sm">seq {run.last_event_sequence}</span>
        <span className="text-sm">Last event <Time value={lastSeen} /></span>
        <span className="text-sm" data-testid="stream-state">{STREAM_TEXT[stream]}</span>
        <span className="text-sm text-muted">Snapshot projected <Time value={run.projected_at} /></span>
        <Link className="text-sm underline" to={runPath(runId, "context")}>Context Inspector</Link>
      </div>
      {stream === "closed" && closeReason === "403" ? (
        <p role="alert" className="mb-4 rounded-md border border-danger p-2 text-sm" data-testid="stream-forbidden">
          Live updates stopped: the server refused this run to your account (403). You may no longer have permission to view it. The data on screen is not updating.
        </p>
      ) : null}
      {disconnected ? (
        <p role="alert" className="mb-4 rounded-md border border-waiting p-2 text-sm" data-testid="stale-warning">
          Live updates are {stream === "reconnecting" ? "reconnecting" : "disconnected"}. The data may be stale. Last event: {lastSeen ?? "none received"}.
        </p>
      ) : null}
      {resynced ? <p role="status" className="mb-4 text-sm text-muted">The view was resynchronised from a new snapshot. The timeline shows events received since the first load.</p> : null}

      <div className="mb-4 grid gap-3 md:grid-cols-3" aria-label="Run summary">
        <section className="console-card" aria-label="Execution">
          <h2 className="text-sm font-semibold">Execution</h2>
          <p className="text-sm">Plan revision {run.current_plan_revision ?? "UNKNOWN"}, step {run.active_step_id ?? "none active"}</p>
          <p className="text-sm">{run.pending_command_count} pending command(s), {run.unresolved_effect_count} unresolved effect(s)</p>
        </section>
        <section className="console-card" aria-label="Privacy">
          <h2 className="text-sm font-semibold">Privacy</h2>
          <p className="text-sm text-muted">Unavailable. The run projection does not report privacy filter results.</p>
        </section>
        <section className="console-card" aria-label="Policy">
          <h2 className="text-sm font-semibold">Policy</h2>
          <p className="text-sm text-muted">Unavailable. The run projection does not report the policy version or epoch.</p>
        </section>
      </div>

      <section aria-label="Steering" className="mb-4 rounded-md border border-line p-3">
        <h2 className="mb-2 text-base font-semibold">Steering</h2>
        <SteeringPanel
          run={run}
          controlRevision={controlRevision}
          actions={actions}
          clarificationId={clarificationId}
          pendingTypes={pendingTypes}
          onAck={(c) => {
            setAcks((a) => [c, ...a]);
            refresh();
          }}
          onConflict={refresh}
        />
        <h3 className="mt-4 text-sm font-semibold">Pending and recent commands</h3>
        {merged.length === 0 ? (
          <p className="text-sm text-muted">No commands have been sent to this run.</p>
        ) : (
          <ul className="mt-1 grid gap-2" aria-label="Commands">
            {merged.slice(0, 10).map((c) => <CommandRow key={c.command_id} c={c} />)}
          </ul>
        )}
      </section>

      {uncertain.length > 0 ? (
        <section aria-label="Unresolved outcomes" className="mb-4 rounded-md border border-waiting p-3">
          <h2 className="text-base font-semibold">Unresolved outcome</h2>
          <ul className="text-sm">
            {uncertain.map((a) => (
              <li key={a.id}>
                {a.capability.key}: {a.status}, receipt {a.receipt?.verification_state ?? "none"}. Reconcile it from the Evidence tab.
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      <div className="grid gap-4 lg:grid-cols-5">
        <section className="lg:col-span-3" aria-label="Execution graph">
          <div className="mb-2 flex items-center justify-between">
            <h2 className="text-base font-semibold">Execution</h2>
            <div role="group" aria-label="View" className="flex gap-1">
              {(["graph", "list"] as const).map((v) => (
                <button key={v} type="button" aria-pressed={view === v} onClick={() => setView(v)} className={`min-h-8 rounded-md border px-3 text-sm ${view === v ? "border-focus font-semibold" : "border-line"}`}>
                  {v === "graph" ? "Graph" : "List"}
                </button>
              ))}
            </div>
          </div>
          <QueryBoundary query={actionsQ} endpoint="GET /v1/runs/{id}/actions" label="Actions">
            {(p) => (
              <>
                {view === "graph" ? <MissionGraph nodes={nodes} edges={edges} selectedId={selectedId} onSelect={select} reducedMotion={reducedMotion} /> : <MissionList nodes={nodes} selectedId={selectedId} onSelect={select} />}
                {p.next_cursor ? <p className="mt-2 text-sm text-muted">Only the first {p.items.length} actions are drawn. Open the Run Explorer for the rest.</p> : null}
              </>
            )}
          </QueryBoundary>
        </section>

        <aside className="lg:col-span-2" aria-label="Node inspector">
          <h2 className="mb-2 text-base font-semibold">Inspector</h2>
          {!selected ? (
            <p className="text-sm text-muted">Select a node to see its details.</p>
          ) : (
            <div className="rounded-md border border-line p-3" data-testid="inspector">
              <div className="flex items-start justify-between gap-2">
                <h3 className="font-semibold">{selected.title} <span className="text-xs font-normal text-muted">{selected.kind}</span></h3>
                <button type="button" onClick={clear} className="min-h-8 rounded-md border border-line px-2 text-sm">Close</button>
              </div>
              {selected.status ? <div className="my-1"><StatusBadge status={selected.status} /></div> : null}
              <p className="text-sm">{selected.summary}</p>
              {selected.kind === "context" ? <p className="mt-2 text-sm"><Link className="underline" to={runPath(runId, "context")}>Open the Context Inspector</Link></p> : null}
              {selectedAction ? (
                <>
                  <ActionDetail a={selectedAction} />
                  <KeyValue className="mt-2" items={[{ label: "Action ID", value: selectedAction.id, mono: true }, { label: "Action hash", value: selectedAction.canonical_hash, mono: true }, { label: "Revision", value: String(selectedAction.revision) }, { label: "Created", value: <Time value={selectedAction.created_at} /> }]} />
                  {selected.kind === "approval" || selected.status === "awaiting_approval" ? (
                    <button type="button" onClick={() => setDrawerAction(selectedAction.id)} className="mt-3 min-h-8 rounded-md border border-focus px-3 text-sm font-semibold">Open review drawer</button>
                  ) : null}
                </>
              ) : null}
            </div>
          )}
        </aside>
      </div>

      <div className="mt-6">
        <Tabs
          label="Run evidence"
          items={[
            {
              id: "timeline",
              label: "Timeline",
              content:
                timeline.length === 0 ? (
                  <p role="status" className="text-muted">No activity has been seen yet.</p>
                ) : (
                  <ol className="grid gap-1 text-sm" aria-label="Run timeline">
                    {timeline.map((t) => (
                      <li key={t.key}>
                        <Time value={t.at} /> {t.sequence !== undefined ? <span className="mono">#{t.sequence}</span> : null} {t.label} <span className="text-xs text-muted">({t.source})</span>
                      </li>
                    ))}
                  </ol>
                ),
            },
            { id: "comparison", label: "Shadow comparison", content: <ShadowComparisonPanel runId={runId} /> },
            {
              id: "evidence",
              label: "Sanitized evidence",
              content: (
                <div className="grid gap-6">
                  <ActionsPanel runId={runId} canReconcile={can("action:reconcile")} selectedId={selectedAction?.id} onSelect={(a) => select(`tool:${a.id}`)} />
                  <div>
                    <h3 className="mb-2 text-sm font-semibold">Artifacts</h3>
                    <ArtifactsPanel runId={runId} />
                  </div>
                </div>
              ),
            },
          ]}
        />
      </div>
      {drawerAction ? <ApprovalDrawer runId={runId} actionId={drawerAction} open onOpenChange={(o) => !o && setDrawerAction(undefined)} /> : null}
    </>
  );
}

function MissionRun({ id }: { id: string }) {
  const query = useApiQuery({
    key: runKey(id),
    fetcher: (client, signal) => client.GET("/v1/runs/{id}", { params: { path: { id } }, signal }),
  });
  return (
    <>
      {/* Loading and error states keep the page's single h1; the loaded view renders its own header. */}
      {query.data ? null : <PageHeader title="Mission Control" breadcrumbs={[{ label: "Runs", to: "/runs" }, { label: "Mission Control" }]} />}
      <QueryBoundary query={query} endpoint="GET /v1/runs/{id}" label="Run">{(run) => <Mission runId={id} run={run} />}</QueryBoundary>
    </>
  );
}

export default function MissionPage() {
  const { id } = useParams();
  return id ? <MissionRun id={id} /> : <RunPicker title="Mission Control" description="Choose a run to supervise." target="mission" />;
}
