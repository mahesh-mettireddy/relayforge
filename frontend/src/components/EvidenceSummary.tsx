import type { ReactNode } from "react";

const metricTone = { success: "text-success", waiting: "text-waiting", danger: "text-danger" } as const;

export function MetricCards({ items }: { items: readonly {
  label: string;
  value: number | string | undefined;
  tone?: keyof typeof metricTone;
}[] }) {
  return (
    <dl className="console-metrics">
      {items.map(({ label, value, tone }) => (
        <div className="console-card" key={label}>
          <dt className="text-xs font-medium text-muted">{label}</dt>
          <dd className={`console-metric-value ${value === undefined ? "text-muted" : tone ? metricTone[tone] : ""}`}>
            {value ?? "UNKNOWN"}
          </dd>
        </div>
      ))}
    </dl>
  );
}

/** Omit the visualization when the inputs cannot describe an observed fraction. */
export function reportedFraction(value: number | undefined, total: number | undefined): value is number {
  return value !== undefined && total !== undefined && Number.isSafeInteger(value) && Number.isSafeInteger(total) &&
    value >= 0 && total > 0 && value <= total;
}

export function TechnicalDetails({ label = "Technical details", children }: { label?: string; children: ReactNode }) {
  return (
    <details className="console-details">
      <summary>{label}</summary>
      <div className="console-details__body">{children}</div>
    </details>
  );
}
