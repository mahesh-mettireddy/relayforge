import { type QueryClient, useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, type ReactNode, useCallback, useContext, useMemo, useState } from "react";
import { useApi } from "../api/context";
import type { DisplayError } from "../api/client";
import { CSRF_HEADER, readCsrfToken } from "../api/csrf";
import { ApiRequestError, isApiRequestError, unwrap } from "../api/errors";
import type { components } from "../api/generated/schema";
import type { Scope } from "../api/queryKeys";

export const LOGIN_PATH = "/auth/login";
export const LOGOUT_PATH = "/auth/logout";
export const SESSION_KEY = ["session", "me"] as const;

type MeBody = components["schemas"]["Me"];

export interface Me {
  principalId: string;
  workspaceId: string;
  roles: string[];
  permissions: string[];
}

const strings = (v: unknown[]): string[] => v.filter((x): x is string => typeof x === "string");

/** GET /v1/me types principal and workspace_id loosely. Anything that is not the documented shape is rejected. */
export function parseMe(body: MeBody): Me {
  const p = body.principal;
  const principalId = p && typeof p === "object" && "id" in p && typeof p.id === "string" ? p.id : "";
  const workspaceId = typeof body.workspace_id === "string" ? body.workspace_id : "";
  if (!principalId || !workspaceId) throw new ApiRequestError({ status: 200, kind: "server" });
  return { principalId, workspaceId, roles: strings(body.roles), permissions: strings(body.permissions) };
}

export type Session =
  | { status: "loading" }
  | { status: "unauthenticated" }
  | { status: "error"; error: DisplayError; retry: () => void }
  | { status: "authenticated"; me: Me; scope: Scope };

interface SessionContextValue {
  session: Session;
  signOut: () => Promise<void>;
  signOutState: "idle" | "pending" | "failed";
}

const SessionContext = createContext<SessionContextValue | null>(null);

/** Session from GET /v1/me. The browser holds the cookie only. Nothing about it is written to storage (UI-07). */
export function SessionProvider({ children, fetchImpl }: { children: ReactNode; fetchImpl?: typeof fetch }) {
  const api = useApi();
  const queryClient = useQueryClient();
  const [signOutState, setSignOutState] = useState<"idle" | "pending" | "failed">("idle");

  const me = useQuery({
    queryKey: SESSION_KEY,
    queryFn: async () => parseMe(await unwrap(() => api.GET("/v1/me"))),
    refetchOnWindowFocus: false,
  });

  const signOut = useCallback(async () => {
    setSignOutState("pending");
    try {
      await postLogout(fetchImpl ?? ((i, init) => fetch(i, init)));
    } catch {
      setSignOutState("failed");
      return;
    }
    await dropSessionCache(queryClient);
    setSignOutState("idle");
  }, [fetchImpl, queryClient]);

  const session: Session = useMemo(() => {
    // A 401 on a refetch wins over cached data: the session is gone (logout, expiry or revocation).
    if (me.isError && isApiRequestError(me.error) && me.error.display.kind === "unauthenticated") return { status: "unauthenticated" };
    if (me.data) {
      return { status: "authenticated", me: me.data, scope: { tenantId: me.data.workspaceId, principalId: me.data.principalId } };
    }
    if (me.isError) {
      const error = isApiRequestError(me.error) ? me.error.display : ({ status: null, kind: "network" } as const);
      return { status: "error", error, retry: () => void me.refetch() };
    }
    return { status: "loading" };
  }, [me]);

  const value = useMemo(() => ({ session, signOut, signOutState }), [session, signOut, signOutState]);
  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

/** The server revokes the session. 204 is success. Any other status leaves the user signed in and says so. */
export async function postLogout(fetchImpl: (input: string, init?: RequestInit) => Promise<Response>): Promise<void> {
  const token = readCsrfToken();
  const res = await fetchImpl(LOGOUT_PATH, {
    method: "POST",
    credentials: "same-origin",
    headers: token ? { [CSRF_HEADER]: token } : {},
  });
  if (res.status !== 204) throw new Error(`logout failed (${res.status})`);
}

/** After logout every cached read belongs to a principal that is gone. Drop all of it (UI-49). */
export async function dropSessionCache(queryClient: QueryClient): Promise<void> {
  await queryClient.cancelQueries();
  queryClient.removeQueries({ predicate: (q) => q.queryKey[0] !== SESSION_KEY[0] });
  await queryClient.invalidateQueries({ queryKey: SESSION_KEY });
}

export function useSessionContext(): SessionContextValue {
  const v = useContext(SessionContext);
  if (!v) throw new Error("SessionProvider is missing");
  return v;
}

export const useSession = (): Session => useSessionContext().session;

/** Scope for query keys. Only call below RequireSession. */
export function useScope(): Scope {
  const s = useSession();
  if (s.status !== "authenticated") throw new Error("useScope requires an authenticated session");
  return s.scope;
}
