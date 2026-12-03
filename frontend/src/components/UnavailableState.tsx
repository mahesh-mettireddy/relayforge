import type { DisplayError } from "../api/client";

/**
 * Truthful state for an endpoint the backend does not serve (404 router miss, 501, 503).
 * It shows no data and never implies the feature works.
 */
export function UnavailableState({
  title = "Unavailable",
  endpoint,
  error,
  onRetry,
}: {
  title?: string;
  /** Contract endpoint that could not be read, for example "GET /v1/policies". */
  endpoint?: string;
  error?: DisplayError | undefined;
  onRetry?: (() => void) | undefined;
}) {
  return (
    <section role="status" data-testid="unavailable" className="rounded-md border border-dashed border-line bg-surface p-6">
      <h2 className="text-base font-semibold">{title}</h2>
      <p className="mt-2 text-muted">
        This data is UNAVAILABLE. The backend does not serve it yet or is not reachable. Nothing shown here is a measurement.
      </p>
      {endpoint ? <p className="mono mt-2 text-muted">{endpoint}</p> : null}
      {error?.requestId ? (
        <p className="mt-2 text-muted">
          Request ID: <span className="mono">{error.requestId}</span>
        </p>
      ) : null}
      {onRetry ? (
        <button type="button" onClick={onRetry} className="mt-3 min-h-6 rounded-md border border-line px-3 py-1">
          Retry
        </button>
      ) : null}
    </section>
  );
}
