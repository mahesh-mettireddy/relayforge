import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { SessionControl } from "../auth/SessionControl";
import { createFakeBackend, TestSession } from "../testing/session";

afterEach(() => vi.restoreAllMocks());

const logoutRoute = (status: number) => ({ "POST /auth/logout": () => new Response(null, { status }) });

describe("sign out", () => {
  it("posts /auth/logout with the CSRF header and returns to the signed-out state on 204", async () => {
    vi.spyOn(document, "cookie", "get").mockReturnValue("__Host-rf_csrf=tok-logout");
    const backend = createFakeBackend({ routes: logoutRoute(204) });
    render(
      <TestSession backend={backend}>
        <SessionControl />
      </TestSession>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByRole("link", { name: "Sign in" })).toHaveAttribute("href", "/auth/login");
    const logout = backend.calls.find((c) => c.url.endsWith("/auth/logout"));
    expect(logout?.method).toBe("POST");
    expect(logout?.headers.get("X-CSRF-Token")).toBe("tok-logout");
  });

  it("stays signed in and says so when logout fails", async () => {
    const backend = createFakeBackend({ routes: logoutRoute(403) });
    render(
      <TestSession backend={backend}>
        <SessionControl />
      </TestSession>,
    );
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Sign out failed. You are still signed in.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled());
  });
});
