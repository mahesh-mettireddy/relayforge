/**
 * UI-08: "no data", "unknown" and a measured zero are different things and are displayed differently.
 * A measured value always carries its window and sample size.
 */
export type Metric =
  | { kind: "unknown" }
  | { kind: "no_data"; reason?: string }
  | { kind: "value"; value: number | string; unit?: string; window: string; sampleSize: number; asOf: string };

export function describeMetric(m: Metric): string {
  switch (m.kind) {
    case "unknown":
      return "Unknown";
    case "no_data":
      return m.reason ? `No data: ${m.reason}` : "No data";
    case "value":
      return `${m.value}${m.unit ? ` ${m.unit}` : ""}`;
  }
}

export function MetricValue({ metric }: { metric: Metric }) {
  return (
    <div>
      <div className={metric.kind === "value" ? "mono text-xl" : "text-muted italic"}>{describeMetric(metric)}</div>
      {metric.kind === "value" ? (
        <div className="text-xs text-muted">
          Window {metric.window}, n={metric.sampleSize}, as of <time dateTime={metric.asOf}>{metric.asOf}</time>
        </div>
      ) : null}
    </div>
  );
}
