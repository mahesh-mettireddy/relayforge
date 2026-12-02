export type Rec = Record<string, unknown>;
export const rec = (v: unknown): Rec | undefined => (v && typeof v === "object" && !Array.isArray(v) ? (v as Rec) : undefined);
export const str = (v: unknown): string | undefined => (typeof v === "string" && v !== "" ? v : undefined);
export const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);

export type MetricState = "MEASURED" | "UNKNOWN" | "UNAVAILABLE";

export interface OpsMetric {
  name: string;
  /** Present only when the API reports MEASURED with a numeric or string value. Null is never turned into zero. */
  value: number | string | undefined;
  state: MetricState;
  unit: string | undefined;
}

export interface OpsView {
  window: string | undefined;
  sampleCount: number | undefined;
  metrics: OpsMetric[];
  queues: unknown;
  circuits: unknown;
  connectors: unknown;
  recovery: unknown;
  freshness: unknown;
}

export function parseOperations(raw: unknown): OpsView {
  const r = rec(raw) ?? {};
  const metrics = (Array.isArray(r.metrics) ? r.metrics : []).flatMap((m): OpsMetric[] => {
    const o = rec(m);
    const name = str(o?.name);
    if (!o || !name) return [];
    const v = typeof o.value === "number" || typeof o.value === "string" ? o.value : undefined;
    const declared = o.state === "MEASURED" || o.state === "UNAVAILABLE" ? o.state : "UNKNOWN";
    // MEASURED without a value is not a measurement.
    const state: MetricState = declared === "MEASURED" && v === undefined ? "UNKNOWN" : declared;
    return [{ name, value: state === "MEASURED" ? v : undefined, state, unit: str(o.unit) }];
  });
  return {
    window: str(r.window),
    sampleCount: num(r.sample_count),
    metrics,
    queues: r.queues,
    circuits: r.circuit_states,
    connectors: r.connector_health,
    recovery: r.recovery_status,
    freshness: r.freshness,
  };
}

export type HealthState = "healthy" | "degraded" | "unavailable" | "unknown";
export const toHealthState = (v: unknown): HealthState =>
  v === "healthy" || v === "degraded" || v === "unavailable" ? v : "unknown";

export interface HealthComponent {
  name: string;
  state: HealthState;
  checkedAt: string | undefined;
}

export function parseHealthDetail(raw: unknown): HealthComponent[] {
  const list = rec(raw)?.components;
  return (Array.isArray(list) ? list : []).flatMap((c): HealthComponent[] => {
    const o = rec(c);
    const name = str(o?.name);
    return o && name ? [{ name, state: toHealthState(o.state), checkedAt: str(o.checked_at) }] : [];
  });
}

/** Scalar view of a projected structure. Nested objects are dropped so only flat, sanitized values are shown (UI-122). */
export type Row = Record<string, string>;
export function scalarRows(v: unknown): { rows: Row[]; columns: string[] } | undefined {
  const items = Array.isArray(v) ? v : rec(v) ? Object.entries(v as Rec).map(([k, val]) => (rec(val) ? { name: k, ...(val as Rec) } : { name: k, value: val })) : undefined;
  if (!items) return undefined;
  const rows = items.flatMap((i): Row[] => {
    const o = rec(i);
    if (!o) return [];
    const row: Row = {};
    for (const [k, val] of Object.entries(o)) {
      if (typeof val === "string" || typeof val === "number" || typeof val === "boolean") row[k] = String(val);
      else if (val === null) row[k] = "UNKNOWN";
    }
    return [row];
  });
  const columns = [...new Set(rows.flatMap((r) => Object.keys(r)))];
  return { rows, columns };
}
