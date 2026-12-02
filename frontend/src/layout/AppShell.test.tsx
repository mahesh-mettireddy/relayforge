import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { MENUS } from "../routes/menus";
import { routes } from "../routes/router";
import { ThemeProvider } from "../theme/theme";

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <RouterProvider router={router} />
    </ThemeProvider>,
  );
  return router;
}

describe("app shell", () => {
  it("lists all 13 approved menus in README order with Documentation and Settings last", async () => {
    renderAt("/");
    const nav = await screen.findByRole("navigation", { name: "Primary" });
    const labels = within(nav).getAllByRole("link").map((a) => a.textContent);
    expect(labels).toEqual([
      "Overview",
      "Mission Control",
      "Workflow Studio",
      "Forge Registry",
      "Agent Profiles",
      "Governance Center",
      "Approval Inbox",
      "Run Explorer",
      "Context Inspector",
      "Evaluation Lab",
      "Operations",
      "Documentation",
      "Settings",
    ]);
  });

  it.each(MENUS.map((m) => [m.label, m.path] as const))("%s route renders one h1 and an honest not-connected state", async (label, path) => {
    renderAt(path);
    expect(await screen.findByRole("heading", { level: 1, name: label })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(await screen.findByTestId("not-connected")).toHaveTextContent("Not yet connected");
    // No fabricated figures: the placeholder shows no multi-digit numbers.
    expect(screen.getByRole("main").textContent).not.toMatch(/\b\d{2,}\b/);
  });

  it("serves the spec's parameterised routes", async () => {
    renderAt("/runs/abc/mission");
    expect(await screen.findByRole("heading", { level: 1, name: "Mission Control" })).toBeInTheDocument();
    renderAt("/runs/abc/context");
    expect(await screen.findAllByRole("heading", { level: 1, name: "Context Inspector" })).not.toHaveLength(0);
  });

  it("shows a not-found page for unknown routes", async () => {
    renderAt("/nope");
    expect(await screen.findByRole("heading", { level: 1, name: "Not found" })).toBeInTheDocument();
  });

  it("does not present unimplemented top-bar controls as usable", async () => {
    renderAt("/");
    expect(await screen.findByRole("button", { name: /Workspace: Unavailable/ })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Search: Unavailable/ })).toBeDisabled();
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("has a skip link and landmarks", async () => {
    renderAt("/");
    expect(await screen.findByRole("link", { name: "Skip to main content" })).toHaveAttribute("href", "#main");
    expect(screen.getByRole("banner")).toBeInTheDocument();
    expect(screen.getByRole("main")).toBeInTheDocument();
  });

  it("toggles the sidebar with [ and not inside text fields", async () => {
    const user = userEvent.setup();
    renderAt("/");
    await screen.findByRole("navigation", { name: "Primary" });
    await user.keyboard("[[");
    expect(screen.queryByRole("navigation", { name: "Primary" })).not.toBeInTheDocument();
    await user.keyboard("[[");
    expect(screen.getByRole("navigation", { name: "Primary" })).toBeInTheDocument();
    const select = screen.getByRole("combobox", { name: "Theme" });
    select.focus();
    await user.keyboard("[[");
    expect(screen.getByRole("navigation", { name: "Primary" })).toBeInTheDocument();
  });
});
