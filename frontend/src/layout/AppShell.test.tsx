import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { MENUS } from "../routes/menus";
import { routes } from "../routes/router";
import { QueryClient } from "@tanstack/react-query";
import { AppProviders } from "../AppProviders";
import { createApiClient } from "../api/client";

// No backend in these tests: every request fails like an unreachable server.
const unreachable = (() => Promise.reject(new TypeError("unreachable"))) as unknown as typeof fetch;
/** Menus with a real page. They show data or an explicit session state, never the not-connected placeholder. */
const LIVE = new Set(["Overview", "Mission Control", "Run Explorer"]);

function renderAt(path: string) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <AppProviders queryClient={new QueryClient({ defaultOptions: { queries: { retry: false } } })} client={createApiClient("", unreachable)}>
      <RouterProvider router={router} />
    </AppProviders>,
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

  it.each(MENUS.filter((m) => !LIVE.has(m.label)).map((m) => [m.label, m.path] as const))("%s route renders one h1 and an honest not-connected state", async (label, path) => {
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

describe("live menus without a backend", () => {
  it("Run Explorer shows an explicit session error, not data", async () => {
    renderAt("/runs");
    expect(await screen.findByRole("heading", { level: 1, name: "Run Explorer" })).toBeInTheDocument();
    expect(await screen.findByTestId("session-error")).toBeInTheDocument();
    expect(screen.queryByTestId("runs-table")).not.toBeInTheDocument();
  });

  it("Overview shows no figures and marks unimplemented cards as not connected", async () => {
    renderAt("/");
    expect(await screen.findByRole("heading", { level: 1, name: "Overview" })).toBeInTheDocument();
    expect(await screen.findAllByTestId("not-connected-card")).toHaveLength(2);
    expect(screen.queryByTestId("active-runs")).not.toBeInTheDocument();
  });

  it("Mission Control without a run asks for one", async () => {
    renderAt("/mission");
    expect(await screen.findByText("No run selected")).toBeInTheDocument();
  });
});
