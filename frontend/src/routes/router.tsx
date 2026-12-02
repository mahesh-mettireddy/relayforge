import type { RouteObject } from "react-router";
import { AppShell } from "../layout/AppShell";
import { EXTRA_ROUTES, MENUS, type MenuId } from "./menus";

// UI-20: each route code-splits its page module.
// Menus whose endpoints the API serves have a real page. The rest keep the honest not-connected page.
// /runs/:id resolves to the Run Explorer menu and shows the detail; /runs/:id/mission to Mission Control.
const page = (id: MenuId, detail = false) => async () => {
  if (id === "overview") return { Component: (await import("../pages/OverviewPage")).default };
  if (id === "runs") return { Component: detail ? (await import("../pages/RunDetailPage")).default : (await import("../pages/RunsPage")).default };
  if (id === "mission") return { Component: (await import("../pages/MissionPage")).default };
  const { default: MenuPage } = await import("../pages/MenuPage");
  return { element: <MenuPage id={id} /> };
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
      ...EXTRA_ROUTES.map((r): RouteObject => ({ path: r.path.slice(1), lazy: page(r.id, r.path === "/runs/:id") })),
      { path: "*", lazy: NotFound },
    ],
  },
];
