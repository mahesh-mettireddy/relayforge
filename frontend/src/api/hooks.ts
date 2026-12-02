import { useMutation, useQuery, type UseMutationOptions, type UseMutationResult, type UseQueryOptions, type UseQueryResult } from "@tanstack/react-query";
import { useEffect } from "react";
import { useSession } from "../session/SessionProvider";
import type { ApiClient, DisplayError } from "./client";
import { ApiError, isUnavailable, toApiError, unwrap } from "./errors";
import { scopedKey } from "./queryKeys";

type Fetched<D> = { data?: D; error?: unknown; response: Response };

export type ApiQueryResult<D> = UseQueryResult<D, ApiError> & {
  /** Display-safe error, if the request failed. */
  displayError: DisplayError | undefined;
  /** True when the backend does not serve this endpoint (404 router miss, 501, 503). Show UnavailableState. */
  unavailable: boolean;
};

export type ApiQueryOptions<D> = Omit<UseQueryOptions<D, ApiError>, "queryKey" | "queryFn"> & {
  /** Key parts after the tenant and principal prefix. Use endpointKey-style parts: method, path, params. */
  key: readonly unknown[];
  fetcher: (client: ApiClient, signal: AbortSignal) => Promise<Fetched<D>>;
};

/** GET helper. The key is partitioned by tenant and principal, requests abort with the session, errors map to ApiError. */
export function useApiQuery<D>({ key, fetcher, enabled = true, ...rest }: ApiQueryOptions<D>): ApiQueryResult<D> {
  const { client, scope, status, reportUnauthenticated } = useSession();
  const ready = status === "authenticated" && scope !== undefined;
  const result = useQuery<D, ApiError>({
    retry: (count, err) => count < 2 && !isUnavailable(err.display) && (err.display.retryable === true || err.display.kind === "network"),
    ...rest,
    queryKey: ready ? scopedKey(scope, ...key) : ["session-not-ready"],
    queryFn: async ({ signal }) => {
      try {
        return unwrap(await fetcher(client, signal));
      } catch (e) {
        throw toApiError(e);
      }
    },
    enabled: ready && enabled,
  });
  const displayError = result.error?.display;
  useEffect(() => {
    if (displayError?.kind === "unauthenticated") reportUnauthenticated();
  }, [displayError?.kind, reportUnauthenticated]);
  return Object.assign(result, { displayError, unavailable: isUnavailable(displayError) }) as ApiQueryResult<D>;
}

export type ApiMutationOptions<D, V> = Omit<UseMutationOptions<D, ApiError, V>, "mutationFn"> & {
  mutator: (client: ApiClient, variables: V, signal: AbortSignal) => Promise<Fetched<D>>;
};

/** Mutation helper. CSRF is added by the client. Errors map to ApiError. Callers invalidate scoped keys on success. */
export function useApiMutation<D, V = void>({ mutator, ...rest }: ApiMutationOptions<D, V>): UseMutationResult<D, ApiError, V> {
  const { client, sessionScope, reportUnauthenticated } = useSession();
  return useMutation<D, ApiError, V>({
    ...rest,
    mutationFn: async (variables) => {
      try {
        return unwrap(await mutator(client, variables, sessionScope.signal));
      } catch (e) {
        const err = toApiError(e);
        // A 401 on a write means the session expired. Same handling as a read: purge state, show sign-in.
        if (err.display.kind === "unauthenticated") reportUnauthenticated();
        throw err;
      }
    },
  });
}
