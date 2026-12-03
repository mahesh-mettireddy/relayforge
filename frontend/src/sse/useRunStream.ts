import { useEffect, useRef } from "react";
import type { RunEvent, RunSnapshotInfo, StreamState } from "./runStream";
import { createRunStream } from "./runStream";
import { useSession } from "../session/SessionProvider";

/**
 * Opens a run stream for the lifetime of the component and registers it with the session scope so a
 * workspace or identity change closes it. Reports state to the shell connection indicator.
 */
export function useRunStream<S extends RunSnapshotInfo>(args: {
  runId: string | undefined;
  eventsUrl: string;
  fetchSnapshot: (signal: AbortSignal) => Promise<S>;
  onSnapshot: (snapshot: S) => void;
  onEvent: (event: RunEvent) => void;
  onState?: (state: StreamState, info: { reason?: string }) => void;
}): void {
  const { sessionScope, connection, reportUnauthenticated } = useSession();
  const report = useRef(reportUnauthenticated);
  useEffect(() => {
    report.current = reportUnauthenticated;
  });
  const latest = useRef(args);
  useEffect(() => {
    latest.current = args;
  });
  const { runId, eventsUrl } = args;

  useEffect(() => {
    if (!runId) return;
    const id = `run:${runId}`;
    const stream = createRunStream<S>({
      runId,
      url: eventsUrl,
      fetchSnapshot: (s) => latest.current.fetchSnapshot(s),
      onSnapshot: (s) => latest.current.onSnapshot(s),
      onEvent: (e) => latest.current.onEvent(e),
      onAuthFailure: (status) => {
        if (status === 401) report.current();
      },
      onState: (state, info) => {
        latest.current.onState?.(state, info);
        const map = { connected: "connected", reconnecting: "reconnecting", stale: "stale" } as const;
        const conn = state in map ? map[state as keyof typeof map] : "unknown";
        connection.report(id, { state: conn, ...(info.lastEventAt ? { lastEventAt: info.lastEventAt } : {}) });
      },
    });
    const unregister = sessionScope.registerStream(() => stream.close());
    stream.start();
    return () => {
      unregister();
      stream.close();
      connection.remove(id);
    };
  }, [runId, eventsUrl, sessionScope, connection]);
}
