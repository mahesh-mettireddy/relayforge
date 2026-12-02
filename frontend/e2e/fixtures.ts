// TEST FIXTURES ONLY. The production app has no mock backend. These Playwright route interceptions stand in
// for the API so the shell and every page can be rendered in a browser. Nothing here is imported by src/.
import type { Page } from "@playwright/test";

const PERMISSIONS = [
  "identity:read", "run:read", "run:create", "approval:read", "approval:decide", "approval:revoke", "connector:read", "connector:write",
  "connector:validate", "connector:revoke", "capability:read", "contract:read", "contract:write", "contract:publish", "profile:read",
  "activation:read", "activation:publish", "activation:revoke", "grant:read", "grant:write", "eval:read", "eval:run", "feedback:read",
  "feedback:write", "feedback:review", "ops:read", "ops:health_detail", "membership:read", "membership:write", "workspace:read",
  "workspace:write", "audit:export", "action:reconcile",
];

const json = (body: unknown, status = 200) => ({ status, contentType: "application/json", body: JSON.stringify(body) });

/** Serves identity, an empty page for list endpoints, and 501 for singletons. Reads only, no data of any kind is invented. */
export async function installApiFixtures(page: Page, opts: { onWorkspaceHeader?: (ws: string | undefined) => void } = {}) {
  await page.route("**/v1/**", async (route) => {
    const req = route.request();
    const path = new URL(req.url()).pathname;
    opts.onWorkspaceHeader?.(req.headers()["x-workspace"]);
    if (path === "/v1/me") {
      return route.fulfill(
        json({
          principal: { id: "e2e-principal", display_name: "E2E Fixture User", kind: "HUMAN" },
          workspace_id: "e2e-ws-a",
          roles: ["operator"],
          permissions: PERMISSIONS,
        }),
      );
    }
    if (path === "/v1/workspaces") {
      return route.fulfill(
        json({
          items: [
            { id: "e2e-ws-a", slug: "fixture-a", display_name: "Fixture A" },
            { id: "e2e-ws-b", slug: "fixture-b", display_name: "Fixture B" },
          ],
          next_cursor: null,
        }),
      );
    }
    if (req.method() !== "GET") return route.fulfill(json({ code: "NOT_IMPLEMENTED", message: "fixture", request_id: "e2e-req", retryable: false }, 501));
    if (/^\/v1\/(operations|quotas|retention|workspace)/.test(path) || /\/v1\/[^/]+\/[^/]+/.test(path)) {
      return route.fulfill(json({ code: "NOT_IMPLEMENTED", message: "fixture", request_id: "e2e-req", retryable: false }, 501));
    }
    return route.fulfill(json({ items: [], next_cursor: null }));
  });
}
