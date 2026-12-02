import { KeyValue } from "../../components/KeyValue";
import { useSession } from "../../session/SessionProvider";
import { useTheme, type ThemePreference } from "../../theme/theme";

const THEMES: { id: ThemePreference; label: string }[] = [
  { id: "system", label: "Follow system" },
  { id: "light", label: "Light" },
  { id: "dark", label: "Dark" },
];

export function ProfileTab() {
  const { me, workspaces, workspacesUnavailable, activeWorkspaceId, switchWorkspace, switchState } = useSession();
  const { preference, setPreference } = useTheme();
  return (
    <div className="space-y-6">
      <section aria-labelledby="identity-h">
        <h2 id="identity-h" className="mb-2 text-lg font-semibold">
          Identity
        </h2>
        <KeyValue
          items={[
            { label: "Name", value: me?.principal.display_name ?? undefined },
            { label: "Principal ID", value: me?.principal.id, mono: true },
            { label: "Kind", value: me?.principal.kind },
            { label: "Roles", value: me && me.roles.length > 0 ? me.roles.join(", ") : undefined },
          ]}
        />
        <h3 className="mt-3 font-semibold">Permissions</h3>
        {me && me.permissions.length > 0 ? (
          <ul className="mono mt-1 flex flex-wrap gap-2 text-sm" aria-label="Permissions">
            {me.permissions.map((p) => (
              <li key={p} className="rounded-md border border-line px-2">
                {p}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-muted">No permissions were reported.</p>
        )}
      </section>

      <section aria-labelledby="workspace-h">
        <h2 id="workspace-h" className="mb-2 text-lg font-semibold">
          Workspace
        </h2>
        {workspacesUnavailable ? (
          <p className="text-muted">UNAVAILABLE. The workspace list could not be read.</p>
        ) : (
          <>
            <label htmlFor="ws-select" className="block text-sm font-medium">
              Active workspace
            </label>
            <select
              id="ws-select"
              value={activeWorkspaceId ?? ""}
              onChange={(e) => void switchWorkspace(e.target.value)}
              className="mt-1 min-h-8 rounded-md border border-line bg-surface px-2"
            >
              {workspaces.map((w) => (
                <option key={w.id} value={w.id}>
                  {w.display_name ?? w.slug}
                </option>
              ))}
            </select>
            {switchState === "failed" ? (
              <p role="alert" className="mt-2 text-danger">
                Workspace switch failed. The current workspace is unchanged. Try again.
              </p>
            ) : switchState === "not_applied" ? (
              <p role="alert" className="mt-2 text-danger">
                The server did not switch workspace, so the current workspace is unchanged. The backend has no workspace switch endpoint for cookie sessions (X-Workspace is honoured for bearer calls only), so sign out and sign in to use another workspace.
              </p>
            ) : null}
            <p className="mt-1 text-sm text-muted">Switching clears all cached data and open streams for the previous workspace.</p>
          </>
        )}
      </section>

      <section aria-labelledby="prefs-h">
        <h2 id="prefs-h" className="mb-2 text-lg font-semibold">
          Preferences
        </h2>
        <fieldset>
          <legend className="text-sm font-medium">Theme</legend>
          <div className="mt-1 flex flex-wrap gap-4">
            {THEMES.map((t) => (
              <label key={t.id} className="flex min-h-6 items-center gap-2">
                <input type="radio" name="theme" value={t.id} checked={preference === t.id} onChange={() => setPreference(t.id)} />
                {t.label}
              </label>
            ))}
          </div>
        </fieldset>
        <p className="mt-2 text-sm text-muted">The theme is stored only in this browser. No other preference is supported.</p>
      </section>
    </div>
  );
}
