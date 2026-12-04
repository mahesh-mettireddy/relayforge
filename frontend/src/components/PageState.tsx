import { CircleAlert, Inbox } from "lucide-react";
import type { ReactNode } from "react";

/** Cross-cutting page states from UI_UX_SPEC section 5. */
function Panel({ title, children, role }: { title: string; children?: ReactNode; role?: "status" | "alert" }) {
  return (
    <section role={role} className="console-empty">
      <span className="console-empty-icon">
        {role === "alert" ? <CircleAlert aria-hidden="true" size={18} /> : <Inbox aria-hidden="true" size={18} />}
      </span>
      <div className="min-w-0">
        <h2 className="font-semibold">{title}</h2>
        {children ? <div className="mt-1 text-sm text-muted">{children}</div> : null}
      </div>
    </section>
  );
}

export function LoadingState({ label = "Loading" }: { label?: string }) {
  return (
    <div aria-busy="true" role="status" className="rounded-md border border-line bg-surface p-6">
      <span className="sr-only">{label}</span>
      <div className="h-4 w-1/3 rounded-md bg-line" />
      <div className="mt-3 h-4 w-2/3 rounded-md bg-line" />
      <div className="mt-3 h-4 w-1/2 rounded-md bg-line" />
    </div>
  );
}

export function EmptyState({ title, reason }: { title: string; reason?: string }) {
  return (
    <Panel title={title} role="status">
      {reason}
    </Panel>
  );
}

export function ErrorState({ requestId, onRetry }: { requestId?: string | undefined; onRetry?: (() => void) | undefined }) {
  return (
    <Panel title="Something went wrong" role="alert">
      <p>The request failed. No data was changed.</p>
      {requestId ? (
        <p>
          Request ID: <span className="mono">{requestId}</span>
        </p>
      ) : null}
      {onRetry ? (
        <button type="button" onClick={onRetry} className="mt-3 min-h-6 rounded-md border border-line px-3 py-1">
          Retry
        </button>
      ) : null}
    </Panel>
  );
}

/** UI-37: 403 and scoped 404 reveal nothing about whether the resource exists. */
export function ForbiddenState() {
  return <Panel title="You do not have permission to view or change this." role="alert" />;
}

export function NotFoundState({ backTo, backLabel }: { backTo?: ReactNode; backLabel?: string }) {
  return (
    <Panel title="Not found." role="alert">
      {backTo ? <span aria-label={backLabel}>{backTo}</span> : null}
    </Panel>
  );
}

/**
 * Honest placeholder for a menu whose backend endpoints are not bound yet (UI-01, UI-03).
 * It never shows sample data, metrics or a simulated success.
 */
export function NotConnectedState({ purpose, dataSources, tier }: { purpose: string; dataSources: string[]; tier: string }) {
  return (
    <section data-testid="not-connected" className="rounded-md border border-dashed border-line bg-surface p-6">
      <h2 className="text-base font-semibold">Not yet connected</h2>
      <p className="mt-2 text-muted">
        {purpose} This page has no data because it is not connected to the backend yet. Nothing shown here is a measurement.
      </p>
      <dl className="mt-4 grid gap-1 text-sm">
        <dt className="font-medium">Planned release level</dt>
        <dd className="text-muted">{tier}</dd>
        {dataSources.length > 0 ? (
          <>
            <dt className="mt-2 font-medium">Will read from (pending the verified API contract)</dt>
            <dd>
              <ul className="mono text-muted">
                {dataSources.map((s) => (
                  <li key={s}>{s}</li>
                ))}
              </ul>
            </dd>
          </>
        ) : null}
      </dl>
    </section>
  );
}
