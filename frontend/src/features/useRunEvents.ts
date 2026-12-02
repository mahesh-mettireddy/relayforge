import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useReducer, useState } from "react";
import { useApi } from "../api/context";
import { isApiRequestError, unwrap } from "../api/errors";
import { queryKeys } from "../api/queryKeys";
import { useScope } from "../auth/session";
import {
  applyEvent,
  type EventSourceLike,
  initialStreamData,
  type RunEvent,
  RunStream,
  type StopReason,
  type StreamData,
  type StreamStatus,
} from "./runStream";

interface HookState {
  data: StreamData;
  status: StreamStatus;
  stop: StopReason | null;
  /** Set when the stream skipped to a snapshot: events up to and including this sequence are not listed. */
  omittedThrough: number | null;
}

type Action =
  | { type: "event"; event: RunEvent }
  | { type: "status"; status: StreamStatus; stop?: StopReason | undefined }
  | { type: "jump"; sequence: number };

function reduce(state: HookState, a: Action): HookState {
  switch (a.type) {
    case "event": {
      const r = applyEvent(state.data, a.event);
      return r.kind === "applied" ? { ...state, data: r.state } : state;
    }
    case "status":
      return { ...state, status: a.status, stop: a.stop ?? null };
    case "jump":
      return { ...state, data: { ...initialStreamData(a.sequence), lastEventAt: state.data.lastEventAt }, omittedThrough: a.sequence };
  }
}

export type CreateSource = (url: string) => EventSourceLike;
const browserSource: CreateSource = (url) => new EventSource(url, { withCredentials: false }) as unknown as EventSourceLike;

/**
 * Live events for one run, resuming after `afterSequence` (the last_event_sequence of the snapshot the page shows).
 * The same-origin session cookie authenticates the stream; no token is placed in the URL (API-S-08).
 */
export function useRunEvents(runId: string, afterSequence: number, createSource: CreateSource = browserSource) {
  const api = useApi();
  const scope = useScope();
  const queryClient = useQueryClient();
  const [state, dispatch] = useReducer(reduce, undefined, (): HookState => ({
    data: initialStreamData(afterSequence),
    status: "connecting",
    stop: null,
    omittedThrough: null,
  }));
  // The stream resumes from the snapshot the page was first shown with. Later snapshots do not restart it.
  const [startAfter] = useState(afterSequence);

  useEffect(() => {
    const stream = new RunStream({
      runId,
      after: startAfter,
      createSource,
      resnapshot: async () => {
        try {
          const run = await queryClient.fetchQuery({
            queryKey: queryKeys.run(scope, runId),
            queryFn: () => unwrap(() => api.GET("/v1/runs/{id}", { params: { path: { id: runId } } })),
            staleTime: 0,
          });
          return run.last_event_sequence;
        } catch (e) {
          throw { status: isApiRequestError(e) ? e.display.status : null };
        }
      },
      onEvent: (event) => dispatch({ type: "event", event }),
      onJump: (sequence) => dispatch({ type: "jump", sequence }),
      onStatus: (status, stop) => dispatch({ type: "status", status, stop }),
    });
    stream.start();
    return () => stream.stop();
  }, [runId, startAfter, createSource, api, scope, queryClient]);

  return state;
}
