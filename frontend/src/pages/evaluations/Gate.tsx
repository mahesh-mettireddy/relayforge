import type { ReactNode } from "react";
import type { ApiQueryResult } from "../../api/hooks";
import { ErrorState, ForbiddenState, LoadingState, NotFoundState } from "../../components/PageState";
import { UnavailableState } from "../../components/UnavailableState";

/** Consistent loading, unavailable, denied, not found and error states for a query. */
export function Gate<D>({ query, endpoint, label, children }: { query: ApiQueryResult<D>; endpoint: string; label: string; children: (data: D) => ReactNode }) {
  if (query.isPending) return <LoadingState label={`Loading ${label}`} />;
  if (query.unavailable) return <UnavailableState endpoint={endpoint} error={query.displayError} onRetry={() => void query.refetch()} />;
  if (query.displayError?.kind === "forbidden") return <ForbiddenState />;
  if (query.displayError?.kind === "not_found") return <NotFoundState />;
  if (query.isError || query.data === undefined) return <ErrorState requestId={query.displayError?.requestId} onRetry={() => void query.refetch()} />;
  return <>{children(query.data)}</>;
}
