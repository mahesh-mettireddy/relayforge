import type { ConnectionState } from "../layout/ConnectionStatus";

export interface ConnectionSnapshot {
  state: ConnectionState;
  lastEventAt?: string;
}

export interface ConnectionStore {
  subscribe: (cb: () => void) => () => void;
  getSnapshot: () => ConnectionSnapshot;
  /** Reports the state of one stream. Several streams collapse to the worst state. */
  report: (streamId: string, snapshot: ConnectionSnapshot) => void;
  remove: (streamId: string) => void;
  reset: () => void;
}

const RANK: Record<ConnectionState, number> = { connected: 0, unknown: 1, reconnecting: 2, stale: 3, offline: 4 };
const UNKNOWN: ConnectionSnapshot = { state: "unknown" };

/** Aggregates stream states for the shell. With no stream the state is unknown, never connected. */
export function createConnectionStore(): ConnectionStore {
  const streams = new Map<string, ConnectionSnapshot>();
  const listeners = new Set<() => void>();
  let current: ConnectionSnapshot = UNKNOWN;

  const recompute = () => {
    let next: ConnectionSnapshot = UNKNOWN;
    let worst = -1;
    let last: string | undefined;
    for (const s of streams.values()) {
      if (RANK[s.state] > worst) {
        worst = RANK[s.state];
        next = { state: s.state };
      }
      if (s.lastEventAt && (!last || s.lastEventAt > last)) last = s.lastEventAt;
    }
    if (last) next = { ...next, lastEventAt: last };
    if (next.state !== current.state || next.lastEventAt !== current.lastEventAt) {
      current = next;
      for (const l of [...listeners]) l();
    }
  };

  return {
    subscribe(cb) {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    getSnapshot: () => current,
    report(id, snap) {
      streams.set(id, snap);
      recompute();
    },
    remove(id) {
      streams.delete(id);
      recompute();
    },
    reset() {
      streams.clear();
      recompute();
    },
  };
}
