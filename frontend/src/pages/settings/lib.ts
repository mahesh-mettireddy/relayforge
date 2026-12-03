export type Rec = Record<string, unknown>;
export const rec = (v: unknown): Rec | undefined => (v && typeof v === "object" && !Array.isArray(v) ? (v as Rec) : undefined);
export const str = (v: unknown): string | undefined => (typeof v === "string" && v !== "" ? v : undefined);
export const num = (v: unknown): number | undefined => (typeof v === "number" && Number.isFinite(v) ? v : undefined);
export const newKey = (): string => crypto.randomUUID();
/** Quoted revision for If-Match, for example "8". */
export const ifMatch = (revision: string | number): string => `"${String(revision)}"`;

export interface Member {
  id: string;
  principal: string | undefined;
  role: string | undefined;
  status: "ACTIVE" | "REVOKED" | "UNKNOWN";
  /** Needed for If-Match. Undefined means the API did not supply it, so revoke is disabled. */
  revision: string | undefined;
}

export function parseMembers(items: unknown[]): Member[] {
  return items.flatMap((i): Member[] => {
    const o = rec(i);
    const id = str(o?.id);
    if (!o || !id) return [];
    const rev = o.revision ?? o.version;
    const principal = str(o.principal_id) ?? str(rec(o.principal)?.display_name) ?? str(rec(o.principal)?.id);
    return [
      {
        id,
        principal,
        role: str(o.role_key),
        status: o.status === "ACTIVE" || o.status === "REVOKED" ? o.status : "UNKNOWN",
        revision: typeof rev === "number" || (typeof rev === "string" && rev !== "") ? String(rev) : undefined,
      },
    ];
  });
}

export const QUOTA_FIELDS = [
  { key: "max_concurrent_runs", label: "Maximum concurrent runs" },
  { key: "max_runs_per_hour", label: "Maximum runs per hour" },
  { key: "max_artifact_bytes_each", label: "Maximum bytes per artifact" },
  { key: "max_artifact_bytes_total", label: "Maximum artifact bytes in total" },
] as const;
export type QuotaKey = (typeof QUOTA_FIELDS)[number]["key"];

export interface SettingsView {
  revision: string | undefined;
  /** undefined means not configured or not reported. It is shown as NOT SET, never as zero. */
  quotas: Record<QuotaKey, number | undefined>;
  retention: Record<string, number | undefined>;
  /** Decimal strings exactly as the contract sends them. Never converted to a number. */
  budgets: Record<string, string | undefined>;
}

const numMap = (v: unknown): Record<string, number | undefined> => {
  const o = rec(v) ?? {};
  return Object.fromEntries(Object.entries(o).map(([k, val]) => [k, num(val)]));
};

const DECIMAL_STRING = /^[0-9]+(\.[0-9]+)?$/;
const decimalMap = (v: unknown): Record<string, string | undefined> => {
  const o = rec(v) ?? {};
  return Object.fromEntries(Object.entries(o).map(([k, val]) => [k, typeof val === "string" && DECIMAL_STRING.test(val) ? val : undefined]));
};

export function parseSettings(raw: unknown): SettingsView {
  const r = rec(raw) ?? {};
  const q = rec(r.quotas) ?? {};
  const rev = r.revision;
  return {
    revision: typeof rev === "number" || (typeof rev === "string" && rev !== "") ? String(rev) : undefined,
    quotas: Object.fromEntries(QUOTA_FIELDS.map((f) => [f.key, num(q[f.key])])) as SettingsView["quotas"],
    retention: numMap(r.retention_days),
    budgets: decimalMap(r.run_budget_ceilings),
  };
}
