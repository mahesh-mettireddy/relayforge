import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { envelope, json, ME_BODY, routedFetch } from "../testing/fixtures";
import { renderApp } from "../testing/render";
import { parseMe } from "./session";

afterEach(() => vi.restoreAllMocks());

describe("parseMe", () => {
  it("accepts the documented shape", () => {
    expect(parseMe(ME_BODY)).toEqual({ principalId: "principal-synthetic", workspaceId: "tenant-synthetic", roles: ["operator"], permissions: ["run:read"] });
  });
  it("rejects a body without principal id or workspace", () => {
    expect(() => parseMe({ ...ME_BODY, principal: {} })).toThrow();
    expect(() => parseMe({ ...ME_BODY, workspace_id: 7 })).toThrow();
  });
});

const emptyRuns = () => json({ items: [], next_cursor: null });

describe("session in the shell", () => {
  it("shows Sign in and a sign-in link when GET /v1/me answers 401", async () => {
    const { fetch } = routedFetch({ "GET /v1/me": () => envelope("AUTH_REQUIRED", 401), "GET /health/ready": () => json({ status: "ready" }) });
    renderApp("/runs", fetch);
    const prompt = await screen.findByTestId("sign-in-required");
    expect(prompt.querySelector("a")).toHaveAttribute("href", "/auth/login");
    for (const link of screen.getAllByRole("link", { name: "Sign in" })) expect(link).toHaveAttribute("href", "/auth/login");
  });

  it("shows a session error, not a sign-in prompt, when the backend is unavailable", async () => {
    const { fetch } = routedFetch({ "GET /v1/me": () => envelope("SERVICE_UNAVAILABLE", 503) });
    renderApp("/runs", fetch);
    expect(await screen.findByTestId("session-error")).toBeInTheDocument();
    expect(screen.queryByTestId("sign-in-required")).not.toBeInTheDocument();
  });

  it("treats an HTML 200 (a proxy page) as an error, never as a session", async () => {
    const { fetch } = routedFetch({ "GET /v1/me": () => new Response("<html></html>", { status: 200, headers: { "content-type": "text/html" } }) });
    renderApp("/runs", fetch);
    expect(await screen.findByTestId("session-error")).toBeInTheDocument();
  });

  it("loads the page after a valid session and keeps the token out of the URL and storage", async () => {
    const { fetch, calls } = routedFetch({ "GET /v1/me": () => json(ME_BODY), "GET /v1/runs": emptyRuns });
    renderApp("/runs", fetch);
    expect(await screen.findByText("No runs")).toBeInTheDocument();
    expect(screen.getByText("Signed in")).toBeInTheDocument();
    expect(calls.every((c) => !c.url.includes("csrf") && !c.headers.has("authorization"))).toBe(true);
    expect(JSON.stringify(window.localStorage)).not.toContain("csrf");
  });

  it("signs out with the CSRF header and returns to signed-out state", async () => {
    vi.spyOn(document, "cookie", "get").mockReturnValue("__Host-rf_csrf=tok-logout");
    let signedIn = true;
    const { fetch, calls } = routedFetch({
      "GET /v1/me": () => (signedIn ? json(ME_BODY) : envelope("AUTH_REQUIRED", 401)),
      "GET /v1/runs": emptyRuns,
      "POST /auth/logout": () => {
        signedIn = false;
        return new Response(null, { status: 204 });
      },
    });
    renderApp("/runs", fetch);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByTestId("sign-in-required")).toBeInTheDocument();
    const logout = calls.find((c) => c.url.endsWith("/auth/logout"));
    expect(logout?.method).toBe("POST");
    expect(logout?.headers.get("X-CSRF-Token")).toBe("tok-logout");
  });

  it("stays signed in and says so when logout fails", async () => {
    const { fetch } = routedFetch({
      "GET /v1/me": () => json(ME_BODY),
      "GET /v1/runs": emptyRuns,
      "POST /auth/logout": () => envelope("CSRF_FAILED", 403),
    });
    renderApp("/runs", fetch);
    await userEvent.click(await screen.findByRole("button", { name: "Sign out" }));
    expect(await screen.findByText("Sign out failed. You are still signed in.")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByRole("button", { name: "Sign out" })).toBeEnabled());
  });
});
