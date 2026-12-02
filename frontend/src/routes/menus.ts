import {
  Activity,
  BookOpen,
  Bot,
  Boxes,
  ClipboardCheck,
  FlaskConical,
  Gauge,
  Inbox,
  type LucideIcon,
  Radar,
  ScanSearch,
  Settings,
  ShieldCheck,
  Workflow,
} from "lucide-react";

export type MenuId =
  | "overview"
  | "mission"
  | "studio"
  | "registry"
  | "agents"
  | "governance"
  | "approvals"
  | "runs"
  | "context"
  | "evaluations"
  | "operations"
  | "docs"
  | "settings";

export interface MenuDef {
  id: MenuId;
  /** UI-Mnn identifier from docs/README.md. */
  code: string;
  label: string;
  /** Route used by the sidebar link. */
  path: string;
  group: "main" | "lower";
  icon: LucideIcon;
  /** Release level at which the minimum slice is built (UI_UX_SPEC section 8). */
  tier: "L1" | "L2" | "L3";
  /** Purpose shown in the not-yet-connected state. */
  purpose: string;
  /** Contract endpoints the page will read once the verified OpenAPI contract is bound. */
  dataSources: string[];
}

/** The 13 approved menus in README order. Documentation and Settings form the lower group. */
export const MENUS: readonly MenuDef[] = [
  { id: "overview", code: "UI-M01", label: "Overview", path: "/", group: "main", icon: Gauge, tier: "L1",
    purpose: "Runtime health, active and recent runs, pending approvals and connector health.",
    dataSources: ["GET /v1/operations", "GET /v1/runs", "GET /v1/approvals", "GET /v1/connectors"] },
  { id: "mission", code: "UI-M02", label: "Mission Control", path: "/mission", group: "main", icon: Radar, tier: "L1",
    purpose: "Live graph, timeline and inspector for one run.",
    dataSources: ["GET /v1/runs/{id}", "GET /v1/runs/{id}/actions", "GET /v1/runs/{id}/events (SSE)"] },
  { id: "studio", code: "UI-M03", label: "Workflow Studio", path: "/workflows", group: "main", icon: Workflow, tier: "L1",
    purpose: "Read-only workflow contracts and their validation results.",
    dataSources: ["GET /v1/contracts"] },
  { id: "registry", code: "UI-M04", label: "Forge Registry", path: "/connectors", group: "main", icon: Boxes, tier: "L1",
    purpose: "Connectors, capabilities and their health.",
    dataSources: ["GET /v1/connectors"] },
  { id: "agents", code: "UI-M05", label: "Agent Profiles", path: "/agents", group: "main", icon: Bot, tier: "L3",
    purpose: "Agent profiles and model routing.",
    dataSources: ["GET /v1/model-profiles", "GET /v1/prompt-versions"] },
  { id: "governance", code: "UI-M06", label: "Governance Center", path: "/governance", group: "main", icon: ShieldCheck, tier: "L2",
    purpose: "Policies, versions and decisions.",
    dataSources: ["GET /v1/policies"] },
  { id: "approvals", code: "UI-M07", label: "Approval Inbox", path: "/approvals", group: "main", icon: Inbox, tier: "L2",
    purpose: "Pending and decided approvals.",
    dataSources: ["GET /v1/approvals"] },
  { id: "runs", code: "UI-M08", label: "Run Explorer", path: "/runs", group: "main", icon: Activity, tier: "L1",
    purpose: "Search and inspect runs.",
    dataSources: ["GET /v1/runs", "GET /v1/runs/{id}"] },
  { id: "context", code: "UI-M09", label: "Context Inspector", path: "/context", group: "main", icon: ScanSearch, tier: "L3",
    purpose: "Context composition, provenance and token budgets for one run.",
    dataSources: ["GET /v1/runs/{id}/context"] },
  { id: "evaluations", code: "UI-M10", label: "Evaluation Lab", path: "/evaluations", group: "main", icon: FlaskConical, tier: "L1",
    purpose: "Datasets, evaluation runs and results.",
    dataSources: ["GET /v1/eval-datasets", "GET /v1/eval-runs"] },
  { id: "operations", code: "UI-M11", label: "Operations", path: "/operations", group: "main", icon: ClipboardCheck, tier: "L3",
    purpose: "Measured latency, cost and token usage with window and sample size.",
    dataSources: ["GET /v1/operations"] },
  { id: "docs", code: "UI-M12", label: "Documentation", path: "/docs", group: "lower", icon: BookOpen, tier: "L3",
    purpose: "Product and API documentation.",
    dataSources: [] },
  { id: "settings", code: "UI-M13", label: "Settings", path: "/settings", group: "lower", icon: Settings, tier: "L3",
    purpose: "Theme, shortcuts and account.",
    dataSources: [] },
];

export const menuById = (id: MenuId): MenuDef => {
  const m = MENUS.find((x) => x.id === id);
  if (!m) throw new Error(`unknown menu ${id}`);
  return m;
};

/** Extra spec routes that resolve to the same menu (UI_UX_SPEC README table). */
export const EXTRA_ROUTES: readonly { path: string; id: MenuId }[] = [
  { path: "/workflows/:id", id: "studio" },
  { path: "/runs/:id", id: "runs" },
  { path: "/runs/:id/mission", id: "mission" },
  { path: "/runs/:id/context", id: "context" },
  { path: "/connectors/:id", id: "registry" },
  { path: "/approvals/:id", id: "approvals" },
];
