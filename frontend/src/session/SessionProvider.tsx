import { QueryClientProvider, type QueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { createIntentKeys } from "../api/idempotency";
import { createApiClient, CSRF_HEADER, readCsrfToken, type ApiClient, type DisplayError } from "../api/client";
import { ApiError, toApiError, unwrap } from "../api/errors";
import type { components } from "../api/generated/schema";
import type { Scope } from "../api/queryKeys";
import { makeCan } from "./permissions";
import { SessionScope } from "./sessionScope";
import { createConnectionStore, type ConnectionStore } from "../sse/connectionStore";

/** Narrowed views of Me and Workspace. The generated schema leaves several of their fields untyped, so they are validated at this boundary. */
export interface Me {
  principal: { id: string; display_name: string | null; kind: "HUMAN" | "SERVICE" };
  workspace_id: string;
  roles: string[];
  permissions: string[];
  release_profile?: "standard" | "l1-shadow";
}
export interface Workspace {
  id: string;
  slug: string;
  display_name: string | null;
}

const isStr = (v: unknown): v is string => typeof v === "string";
const isStrArray = (v: unknown): v is string[] => Array.isArray(v) && v.every(isStr);

export function parseMe(raw: components["schemas"]["Me"]): Me {
  const p = raw.principal as { id?: unknown; display_name?: unknown; kind?: unknown } | null;
  if (!p || !isStr(p.id) || !isStr(raw.workspace_id) || !isStrArray(raw.roles) || !isStrArray(raw.permissions)) {
    throw new ApiError({ status: null, kind: "client" });
  }
  return {
    principal: { id: p.id, display_name: isStr(p.display_name) ? p.display_name : null, kind: p.kind === "SERVICE" ? "SERVICE" : "HUMAN" },
    workspace_id: raw.workspace_id,
    roles: raw.roles,
    permissions: raw.permissions,
    release_profile: raw.release_profile,
  };
}

export function parseWorkspaces(raw: components["schemas"]["Workspace"][]): Workspace[] {
  return raw.flatMap((w) =>
    isStr(w.id) && isStr(w.slug) ? [{ id: w.id, slug: w.slug, display_name: isStr(w.display_name) ? w.display_name : null }] : [],
  );
}

export type SessionStatus = "loading" | "authenticated" | "unauthenticated" | "unavailable" | "error";

export interface SessionValue {
  status: SessionStatus;
  error?: DisplayError;
  me?: Me;
  workspaces: readonly Workspace[];
  /** True when GET /v1/workspaces failed. The switcher then shows Unavailable. */
  workspacesUnavailable: boolean;
  /** Tenant and principal for query keys. Present only when authenticated. */
  scope?: Scope;
  /** Workspace the server resolved for this session (Me.workspace_id). */
  activeWorkspaceId?: string;
  client: ApiClient;
  queryClient: QueryClient;
  sessionScope: SessionScope;
  connection: ConnectionStore;
  can: (permission: string) => boolean;
  /**
   * Asks the backend to resolve the workspace first. Only when it confirms the requested workspace are requests
   * aborted, streams closed, caches cleared and the new context set. Otherwise the current state is kept.
   */
  switchWorkspace: (workspaceId: string) => Promise<void>;
  /** "not_applied": the server refused the switch or resolved another workspace. "failed": the request failed. */
  switchState: "idle" | "pending" | "not_applied" | "failed";
  /** True when a switch was requested and not confirmed by the server. */
  switchNotApplied: boolean;
  /** Re-reads identity. */
  refresh: () => void;
  /** Called by the data layer on a 401. Purges state and shows the sign-in state. */
  reportUnauthenticated: () => void;
  /** Revokes the server session (POST /auth/logout). Only a 204 signs the user out. */
  signOut: () => Promise<void>;
  signOutState: "idle" | "pending" | "failed";
}

export const LOGIN_PATH = "/auth/login";
export const LOGOUT_PATH = "/auth/logout";

const SessionContext = createContext<SessionValue | null>(null);

export function useSession(): SessionValue {
  const v = useContext(SessionContext);
  if (!v) throw new Error("useSession must be used inside SessionProvider");
  return v;
}

interface State {
  status: SessionStatus;
  error?: DisplayError;
  me?: Me;
  workspaces: readonly Workspace[];
  workspacesUnavailable: boolean;
}

const INITIAL: State = { status: "loading", workspaces: [], workspacesUnavailable: false };

export function SessionProvider({
  queryClient,
  baseUrl = "",
  fetchImpl,
  children,
}: {
  queryClient: QueryClient;
  baseUrl?: string;
  fetchImpl?: typeof fetch;
  children: ReactNode;
}) {
  const sessionScope = useMemo(() => new SessionScope(queryClient), [queryClient]);
  const connection = useMemo(() => createConnectionStore(), []);
  const intents = useMemo(() => createIntentKeys(), []);
  const client = useMemo(
    () =>
      createApiClient(baseUrl, fetchImpl, {
        getWorkspace: () => sessionScope.requestedWorkspace,
        getSignal: () => sessionScope.signal,
        intents,
      }),
    [baseUrl, fetchImpl, sessionScope, intents],
  );

  const [state, setState] = useState<State>(INITIAL);
  const [requestedId, setRequestedId] = useState<string | undefined>(undefined);
  const [switchState, setSwitchState] = useState<SessionValue["switchState"]>("idle");
  const switchSeq = useRef(0);
  const [reload, setReload] = useState(0);
  const identityKey = useRef<string | undefined>(undefined);

  useEffect(() => sessionScope.registerClear(() => connection.reset()), [sessionScope, connection]);
  // Pending intent keys never survive logout, a workspace change or an identity change.
  useEffect(() => sessionScope.registerClear(() => intents.clear()), [sessionScope, intents]);

  useEffect(() => {
    const ctrl = new AbortController();
    let epoch = sessionScope.epoch;
    const stale = () => ctrl.signal.aborted || epoch !== sessionScope.epoch;
    void (async () => {
      try {
        const me = parseMe(unwrap(await client.GET("/v1/me", { signal: ctrl.signal })));
        if (stale()) return;
        const key = `${me.workspace_id}:${me.principal.id}`;
        if (identityKey.current !== undefined && identityKey.current !== key) {
          // Identity or workspace changed underneath the UI: nothing from the old one may remain.
          sessionScope.reset();
          epoch = sessionScope.epoch;
        }
        identityKey.current = key;
        let workspaces: readonly Workspace[] = [];
        let workspacesUnavailable = false;
        try {
          workspaces = parseWorkspaces(unwrap(await client.GET("/v1/workspaces", { signal: ctrl.signal })).items);
        } catch (e) {
          if (stale()) return;
          if (toApiError(e).display.kind === "unauthenticated") throw e;
          workspacesUnavailable = true;
        }
        if (stale()) return;
        setState({ status: "authenticated", me, workspaces, workspacesUnavailable });
      } catch (e) {
        if (stale()) return;
        const display = toApiError(e).display;
        identityKey.current = undefined;
        // Session expiry found on an identity re-read: nothing cached for the old session may remain.
        if (display.kind === "unauthenticated") sessionScope.reset();
        const status: SessionStatus =
          display.kind === "unauthenticated" ? "unauthenticated" : display.kind === "unavailable" ? "unavailable" : "error";
        setState({ status, error: display, workspaces: [], workspacesUnavailable: false });
      }
    })();
    return () => ctrl.abort();
  }, [client, sessionScope, requestedId, reload]);

  const workspacesRef = useRef<readonly Workspace[]>([]);
  useEffect(() => {
    workspacesRef.current = state.workspaces;
  }, [state.workspaces]);

  const currentRef = useRef<State>(INITIAL);
  useEffect(() => {
    currentRef.current = state;
  }, [state]);

  const reportUnauthenticatedRef = useRef<() => void>(() => {});

  const switchWorkspace = useCallback(
    async (workspaceId: string) => {
      const seq = ++switchSeq.current;
      const current = currentRef.current.me;
      if (!current) return;
      if (workspaceId === current.workspace_id) {
        setSwitchState("idle");
        return;
      }
      setSwitchState("pending");
      // Cookie sessions (the web app): POST /v1/session/workspace (api_006) asks the server to replace the session
      // with one bound to the target workspace. The server checks the membership; the old cookie stops working.
      // A bearer client has no server session and gets 400, and then selects the workspace with X-Workspace.
      let cookieOutcome: "confirmed" | "not_applied" | "failed" | "bearer" = "failed";
      try {
        const res = await createApiClient(baseUrl, fetchImpl).POST("/v1/session/workspace", { body: { workspace_id: workspaceId } });
        const status = res.response.status;
        if (status === 401) {
          if (seq === switchSeq.current) reportUnauthenticatedRef.current();
          return;
        }
        if (res.response.ok) cookieOutcome = parseMe(unwrap(res)).workspace_id === workspaceId ? "confirmed" : "not_applied";
        else if (status === 400) cookieOutcome = "bearer";
        else if (status === 403 || status === 404) cookieOutcome = "not_applied";
      } catch {
        cookieOutcome = "failed";
      }
      if (seq !== switchSeq.current) return;
      if (cookieOutcome === "confirmed") {
        // The server session now addresses the target: tear down everything of the old one, then re-read identity.
        sessionScope.reset();
        sessionScope.requestWorkspace(undefined);
        identityKey.current = undefined;
        setSwitchState("idle");
        setState(INITIAL);
        setRequestedId(workspaceId);
        return;
      }
      if (cookieOutcome !== "bearer") {
        setSwitchState(cookieOutcome);
        return;
      }
      // The backend selects a workspace by slug among the caller's memberships (SessionService.select_workspace).
      const target = workspacesRef.current.find((w) => w.id === workspaceId)?.slug ?? workspaceId;
      // Ask the backend first with a separate client. Nothing in the current session is touched yet.
      const probe = createApiClient(baseUrl, fetchImpl, { getWorkspace: () => target });
      let outcome: "confirmed" | "not_applied" | "failed" = "failed";
      try {
        const res = await probe.GET("/v1/me");
        if (res.response.status === 401) {
          if (seq === switchSeq.current) reportUnauthenticatedRef.current();
          return;
        }
        const me = parseMe(unwrap(res));
        outcome = me.workspace_id === workspaceId && me.principal.id === current.principal.id ? "confirmed" : "not_applied";
      } catch {
        outcome = "failed";
      }
      if (seq !== switchSeq.current) return;
      if (outcome !== "confirmed") {
        setSwitchState(outcome);
        return;
      }
      // Confirmed: abort in-flight requests, close streams, clear scoped caches, then set the new context.
      sessionScope.reset();
      sessionScope.requestWorkspace(target);
      identityKey.current = undefined;
      setSwitchState("idle");
      setState(INITIAL);
      setRequestedId(workspaceId);
    },
    [sessionScope, baseUrl, fetchImpl],
  );

  const refresh = useCallback(() => setReload((n) => n + 1), []);

  const reportUnauthenticated = useCallback(() => {
    sessionScope.reset();
    identityKey.current = undefined;
    setState({ status: "unauthenticated", workspaces: [], workspacesUnavailable: false });
  }, [sessionScope]);
  useEffect(() => {
    reportUnauthenticatedRef.current = reportUnauthenticated;
  }, [reportUnauthenticated]);

  // Central 401 handling. Any query or mutation that fails as unauthenticated purges the session, whichever hook or
  // component issued it and whether or not an observer is still mounted (useApiQuery's effect only covers mounted ones).
  useEffect(() => {
    const onError = (error: unknown) => {
      // Deferred: the purge clears the very cache that is notifying us.
      if (toApiError(error).display.kind === "unauthenticated") queueMicrotask(() => reportUnauthenticatedRef.current());
    };
    const unsubQueries = queryClient.getQueryCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "error") onError(event.action.error);
    });
    const unsubMutations = queryClient.getMutationCache().subscribe((event) => {
      if (event.type === "updated" && event.action.type === "error") onError(event.action.error);
    });
    return () => {
      unsubQueries();
      unsubMutations();
    };
  }, [queryClient]);

  const [signOutState, setSignOutState] = useState<"idle" | "pending" | "failed">("idle");
  const signOut = useCallback(async () => {
    setSignOutState("pending");
    try {
      const token = readCsrfToken();
      const res = await (fetchImpl ?? ((i, init) => fetch(i, init)))(`${baseUrl}${LOGOUT_PATH}`, {
        method: "POST",
        credentials: "same-origin",
        headers: token ? { [CSRF_HEADER]: token } : {},
      });
      if (res.status !== 204) throw new Error("logout failed");
    } catch {
      // The session was not revoked. Stay signed in and say so.
      setSignOutState("failed");
      return;
    }
    setSignOutState("idle");
    reportUnauthenticated();
  }, [baseUrl, fetchImpl, reportUnauthenticated]);

  const value = useMemo<SessionValue>(() => {
    const { me } = state;
    const scope: Scope | undefined = me ? { tenantId: me.workspace_id, principalId: me.principal.id } : undefined;
    return {
      status: state.status,
      ...(state.error ? { error: state.error } : {}),
      ...(me ? { me } : {}),
      workspaces: state.workspaces,
      workspacesUnavailable: state.workspacesUnavailable,
      ...(scope ? { scope, activeWorkspaceId: me?.workspace_id } : {}),
      client,
      queryClient,
      sessionScope,
      connection,
      can: makeCan(me?.permissions),
      switchWorkspace,
      switchState,
      switchNotApplied: switchState === "not_applied" || switchState === "failed",
      refresh,
      reportUnauthenticated,
      signOut,
      signOutState,
    };
  }, [state, client, queryClient, sessionScope, connection, switchWorkspace, switchState, refresh, reportUnauthenticated, signOut, signOutState]);

  return (
    <SessionContext.Provider value={value}>
      <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
    </SessionContext.Provider>
  );
}

export { ApiError };
