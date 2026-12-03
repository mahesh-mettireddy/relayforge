import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { MENUS } from "../routes/menus";
import { routes } from "../routes/router";
import { TestSession } from "../testing/session";
import { ThemeProvider } from "../theme/theme";

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <TestSession>
        <RouterProvider router={router} />
      </TestSession>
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

  it.each(MENUS.map((m) => [m.label, m.path] as const))("%s route renders exactly one h1 and is no longer the not-connected stub", async (label, path) => {
    renderAt(path);
    expect(await screen.findByRole("heading", { level: 1, name: label })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    expect(screen.queryByTestId("not-connected")).not.toBeInTheDocument();
  });

  it.each([
    ["/runs/abc", "Run abc"],
    ["/runs/abc/mission", "Mission Control abc"],
    ["/runs/abc/context", "Context Inspector"],
    ["/workflows/w1", "Workflow Studio"],
    ["/connectors/c1", "Forge Registry"],
    ["/approvals/a1", "Approval Inbox"],
  ])("parameterised route %s renders one h1 named %s", async (path, label) => {
    renderAt(path);
    expect(await screen.findByRole("heading", { level: 1, name: label })).toBeInTheDocument();
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
  });

  it("navigates to every menu through the sidebar links", async () => {
    const user = userEvent.setup();
    const router = renderAt("/");
    const nav = await screen.findByRole("navigation", { name: "Primary" });
    for (const m of MENUS) {
      await user.click(within(nav).getByRole("link", { name: m.label }));
      expect(router.state.location.pathname).toBe(m.path);
      expect(await screen.findByRole("heading", { level: 1, name: m.label })).toBeInTheDocument();
    }
  });

  it("shows a not-found page for unknown routes", async () => {
    renderAt("/nope");
    expect(await screen.findByRole("heading", { level: 1, name: "Not found" })).toBeInTheDocument();
  });

  it("does not present unimplemented top-bar controls as usable", async () => {
    renderAt("/");
    expect(await screen.findByRole("button", { name: /Search: Unavailable/ })).toBeDisabled();
    expect(screen.getByText("Not connected")).toBeInTheDocument();
  });

  it("lists the caller's workspaces from the API in the switcher", async () => {
    renderAt("/");
    const select = await screen.findByRole("combobox", { name: "Workspace" });
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Alpha", "Beta"]);
    expect(select).toHaveValue("ws-a");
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

  it("opens the command palette with Ctrl+K, filters navigation targets and navigates", async () => {
    const user = userEvent.setup();
    const router = renderAt("/");
    await screen.findByRole("navigation", { name: "Primary" });
    await user.keyboard("{Control>}k{/Control}");
    const input = await screen.findByRole("combobox", { name: "Go to" });
    expect(input).toHaveFocus();
    const list = screen.getByRole("listbox", { name: "Pages" });
    expect(within(list).getAllByRole("option")).toHaveLength(MENUS.length);
    await user.type(input, "approv");
    expect(within(list).getAllByRole("option")).toHaveLength(1);
    await user.keyboard("{Enter}");
    expect(router.state.location.pathname).toBe("/approvals");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
  });

  it("closes the palette with Escape and restores focus", async () => {
    const user = userEvent.setup();
    renderAt("/");
    const trigger = await screen.findByRole("button", { name: /Command palette/ });
    await user.click(trigger);
    expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });

  it("shows the help dialog with ? and lists every shortcut", async () => {
    const user = userEvent.setup();
    renderAt("/");
    await screen.findByRole("navigation", { name: "Primary" });
    await user.keyboard("?");
    const dialog = await screen.findByRole("dialog", { name: "Keyboard shortcuts" });
    for (const keys of ["Ctrl/Cmd + K", "?", "[", "g then o", "g then r", "g then a"]) {
      expect(within(dialog).getByText(keys)).toBeInTheDocument();
    }
  });

  it.each([
    ["o", "/"],
    ["r", "/runs"],
    ["a", "/approvals"],
  ])("g then %s goes to %s", async (letter, path) => {
    const user = userEvent.setup();
    const router = renderAt("/settings");
    await screen.findByRole("navigation", { name: "Primary" });
    await user.keyboard(`g${letter}`);
    expect(router.state.location.pathname).toBe(path);
  });

  it("ignores g shortcuts in text fields and when turned off", async () => {
    const user = userEvent.setup();
    const router = renderAt("/settings");
    await screen.findByRole("navigation", { name: "Primary" });
    screen.getByRole("combobox", { name: "Theme" }).focus();
    await user.keyboard("gr");
    expect(router.state.location.pathname).toBe("/settings");
    (document.activeElement as HTMLElement).blur();
    await user.keyboard("?");
    await user.click(await screen.findByRole("checkbox", { name: "Enable single-character shortcuts" }));
    await user.keyboard("{Escape}");
    await user.keyboard("gr");
    expect(router.state.location.pathname).toBe("/settings");
    await user.keyboard("{Control>}k{/Control}");
    expect(await screen.findByRole("dialog", { name: "Command palette" })).toBeInTheDocument();
  });
});
