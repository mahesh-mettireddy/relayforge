import type { RouteObject } from "react-router";
import { AppShell } from "../layout/AppShell";
import { EXTRA_ROUTES, MENUS, type MenuId } from "./menus";

/**
 * UI-20: each menu code-splits its own page module at src/pages/<menuid>/index.tsx (default export).
 * A package replaces its folder without editing this file. Sub routes resolve to the same module,
 * which reads route params itself.
 */
const PAGES: Record<MenuId, () => Promise<{ default: React.ComponentType }>> = {
  overview: () => import("../pages/overview"),
  mission: () => import("../pages/mission"),
  studio: () => import("../pages/studio"),
  registry: () => import("../pages/registry"),
  agents: () => import("../pages/agents"),
  governance: () => import("../pages/governance"),
  approvals: () => import("../pages/approvals"),
  runs: () => import("../pages/runs"),
  context: () => import("../pages/context"),
  evaluations: () => import("../pages/evaluations"),
  operations: () => import("../pages/operations"),
  docs: () => import("../pages/docs"),
  settings: () => import("../pages/settings"),
};

const page = (id: MenuId) => async () => {
  const { default: Component } = await PAGES[id]();
  return { Component };
};

const NotFound = async () => {
  const { default: NotFoundPage } = await import("../pages/NotFoundPage");
  return { Component: NotFoundPage };
};

export const routes: RouteObject[] = [
  {
    path: "/",
    element: <AppShell />,
    children: [
      ...MENUS.map((m): RouteObject => (m.path === "/" ? { index: true, lazy: page(m.id) } : { path: m.path.slice(1), lazy: page(m.id) })),
      ...EXTRA_ROUTES.map((r): RouteObject => ({ path: r.path.slice(1), lazy: page(r.id) })),
      { path: "*", lazy: NotFound },
    ],
  },
];
