import { useState } from "react";
import { useApi } from "../api/context";
import { type CheckResult, PROBES, runCheck } from "../features/endpointCheck";
import type { MenuId } from "../routes/menus";

/** Lets the user ask the backend whether this menu's endpoint exists, and shows the real answer. */
export function EndpointCheck({ menu }: { menu: MenuId }) {
  const api = useApi();
  const probe = PROBES[menu];
  const [state, setState] = useState<"idle" | "pending" | CheckResult>("idle");
  if (!probe) return null;
  return (
    <section aria-labelledby="check-h" className="mt-4 rounded-md border border-line bg-surface p-4">
      <h2 id="check-h" className="text-base font-semibold">Backend check</h2>
      <p className="mt-1 text-muted">
        Calls <span className="mono">{probe.endpoint}</span> once and shows the real answer. No data from it is rendered on this page yet.
      </p>
      <button
        type="button"
        disabled={state === "pending"}
        onClick={() => {
          setState("pending");
          void runCheck(api, probe.call).then(setState);
        }}
        className="mt-3 min-h-8 rounded-md border border-line px-3"
      >
        Check endpoint
      </button>
      <div role="status" data-testid="endpoint-result" className="mt-3">
        {state === "idle" ? null : state === "pending" ? (
          <p>Checking</p>
        ) : state.kind === "answered" ? (
          <p>
            The endpoint answered {state.status}
            {state.items !== null ? ` with ${state.items} items` : ""}. Rendering is not built yet.
          </p>
        ) : (
          <p>
            The backend answered {state.error.status ?? "no response"}
            {state.error.code ? ` ${state.error.code}` : ""} ({state.error.kind}).
            {state.error.requestId ? <> Request ID: <span className="mono">{state.error.requestId}</span></> : null}
          </p>
        )}
      </div>
    </section>
  );
}
