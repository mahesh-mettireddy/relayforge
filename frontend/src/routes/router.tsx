import type { RouteObject } from "react-router";
import { AppShell } from "../layout/AppShell";
import { EXTRA_ROUTES, MENUS, type MenuId } from "./menus";

// UI-20: each route code-splits its page module.
const page = (id: MenuId) => async () => {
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
      ...EXTRA_ROUTES.map((r): RouteObject => ({ path: r.path.slice(1), lazy: page(r.id) })),
      { path: "*", lazy: NotFound },
    ],
  },
];
