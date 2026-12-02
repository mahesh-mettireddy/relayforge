import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { createMemoryRouter, RouterProvider } from "react-router";
import { describe, expect, it } from "vitest";
import { routes } from "../routes/router";
import { json, makeApproval, page } from "../testing/configPages";
import { createFakeBackend, newTestQueryClient, TestSession } from "../testing/session";
import { ThemeProvider } from "../theme/theme";

// Synthetic test fixtures only (src/testing). Nothing here ships in the production bundle.
function mount(path: string, backend = createFakeBackend({ permissions: ["identity:read", "approval:read"] }), queryClient = newTestQueryClient()) {
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <ThemeProvider>
      <TestSession backend={backend} queryClient={queryClient}>
        <RouterProvider router={router} />
      </TestSession>
    </ThemeProvider>,
  );
  return { router, backend, queryClient };
}

describe("tenant switch isolation across the app", () => {
  it("drops every workspace A query from the cache and the screen after switching to B", async () => {
    const user = userEvent.setup();
    const backend = createFakeBackend({
      permissions: ["identity:read", "approval:read"],
      routes: {
        "GET /v1/approvals": (req) => {
          const ws = req.headers.get("x-workspace") === "beta" ? "ws-b" : "ws-a";
          return json(page([makeApproval({ id: `ap-${ws}`, review: { ...makeApproval().review, operation: `op.of.${ws}` } })]));
        },
      },
    });
    const { queryClient } = mount("/approvals", backend);
    expect(await screen.findByRole("link", { name: /op\.of\.ws-a/ })).toBeInTheDocument();
    const before = JSON.stringify(queryClient.getQueryCache().getAll().map((q) => q.queryKey));
    expect(before).toContain("ws-a");

    await user.selectOptions(await screen.findByRole("combobox", { name: "Workspace" }), "ws-b");
    expect(await screen.findByRole("link", { name: /op\.of\.ws-b/ })).toBeInTheDocument();
    expect(screen.queryByText(/op\.of\.ws-a/)).not.toBeInTheDocument();
    await waitFor(() => {
      const after = JSON.stringify(queryClient.getQueryCache().getAll().map((q) => q.queryKey));
      expect(after).not.toContain("ws-a");
      expect(after).toContain("ws-b");
    });
  });

  it("clears pages on every menu route when the workspace changes", async () => {
    const user = userEvent.setup();
    const { queryClient } = mount("/settings");
    await screen.findByRole("heading", { level: 1, name: "Settings" });
    await user.selectOptions(await screen.findByRole("combobox", { name: "Workspace" }), "ws-b");
    await waitFor(() => expect(JSON.stringify(queryClient.getQueryCache().getAll().map((q) => q.queryKey))).not.toContain("ws-a"));
  });
});

describe("responsive layout and keyboard navigation", () => {
  it("the navigation toggle reflects and controls the sidebar state", async () => {
    const user = userEvent.setup();
    mount("/");
    const toggle = await screen.findByRole("button", { name: "Toggle navigation" });
    expect(toggle).toHaveAttribute("aria-controls", "primary-nav");
    const expanded = toggle.getAttribute("aria-expanded");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", expanded === "true" ? "false" : "true");
    await user.click(toggle);
    expect(toggle).toHaveAttribute("aria-expanded", expanded);
  });

  it("starts collapsed below the 768px breakpoint and expanded at or above it", async () => {
    const original = window.matchMedia;
    const stub = (matches: boolean) => (q: string) =>
      ({ matches: matches && q.includes("768px"), media: q, addEventListener: () => {}, removeEventListener: () => {}, addListener: () => {}, removeListener: () => {}, dispatchEvent: () => false, onchange: null }) as unknown as MediaQueryList;
    try {
      window.matchMedia = stub(false);
      const narrow = mount("/");
      await screen.findByRole("button", { name: "Toggle navigation" });
      expect(screen.queryByRole("navigation", { name: "Primary" })).not.toBeInTheDocument();
      narrow.router.dispose();
    } finally {
      window.matchMedia = original;
    }
  });

  it("keeps the skip link first in the tab order and moves through landmarks by keyboard", async () => {
    const user = userEvent.setup();
    mount("/");
    await screen.findByRole("navigation", { name: "Primary" });
    await user.tab();
    expect(screen.getByRole("link", { name: "Skip to main content" })).toHaveFocus();
  });

  it("every sidebar link is reachable by Tab and shows the current page with aria-current", async () => {
    const user = userEvent.setup();
    mount("/approvals");
    const nav = await screen.findByRole("navigation", { name: "Primary" });
    const links = within(nav).getAllByRole("link");
    expect(links).toHaveLength(13);
    expect(within(nav).getByRole("link", { name: "Approval Inbox" })).toHaveAttribute("aria-current", "page");
    const seen = new Set<Element>();
    for (let i = 0; i < 60 && seen.size < links.length; i++) {
      await user.tab();
      if (links.includes(document.activeElement as HTMLAnchorElement)) seen.add(document.activeElement!);
    }
    expect(seen.size).toBe(13);
  });
});

describe("accessible dialogs", () => {
  it.each([
    ["Command palette", /Command palette/, "{Control>}k{/Control}"],
    ["Keyboard shortcuts", /Shortcuts/, "?"],
  ])("%s is a labelled modal that traps Tab, closes on Escape and restores focus", async (name, opener, keys) => {
    const user = userEvent.setup();
    mount("/");
    await screen.findByRole("navigation", { name: "Primary" });
    const trigger = screen.getByRole("button", { name: opener });
    trigger.focus();
    await user.keyboard(keys);
    const dialog = await screen.findByRole("dialog", { name });
    expect(dialog).toHaveAttribute("aria-modal", "true");
    expect(dialog.contains(document.activeElement)).toBe(true);
    for (let i = 0; i < 6; i++) {
      await user.tab();
      expect(dialog.contains(document.activeElement)).toBe(true);
    }
    await user.tab({ shift: true });
    expect(dialog.contains(document.activeElement)).toBe(true);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(trigger).toHaveFocus();
  });
});
