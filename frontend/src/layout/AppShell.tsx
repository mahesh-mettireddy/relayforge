import { Command, HelpCircle, Menu as MenuIcon, Network, Search } from "lucide-react";
import { useEffect, useRef, useState, useSyncExternalStore } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";
import { ErrorState, LoadingState } from "../components/PageState";
import { SessionControl } from "../auth/SessionControl";
import { UnavailableState } from "../components/UnavailableState";
import { MENUS, type MenuDef } from "../routes/menus";
import { useSession } from "../session/SessionProvider";
import { useTheme, type ThemePreference } from "../theme/theme";
import { CommandPalette } from "./CommandPalette";
import { ConnectionStatus } from "./ConnectionStatus";
import { HelpDialog } from "./HelpDialog";

const SINGLE_KEYS_STORAGE = "rf.single-key-shortcuts";
/** UI-31: `g` then a letter. */
const GO_TO: Record<string, string> = { o: "/", r: "/runs", a: "/approvals" };
const GO_TIMEOUT_MS = 1500;

function readSingleKeys(): boolean {
  try {
    return window.localStorage.getItem(SINGLE_KEYS_STORAGE) !== "off";
  } catch {
    return true;
  }
}

function isTextTarget(t: EventTarget | null): boolean {
  if (!(t instanceof HTMLElement)) return false;
  return t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName);
}

function NavItem({ menu }: { menu: MenuDef }) {
  const Icon = menu.icon;
  return (
    <li>
      <NavLink
        to={menu.path}
        end={menu.path === "/"}
        className={({ isActive }) =>
          `motion-safe-transition flex min-h-8 items-center gap-2 rounded-md px-3 py-1 ${
            isActive ? "console-nav-active font-semibold" : "console-nav-link"
          }`
        }
      >
        <Icon aria-hidden="true" size={16} />
        <span>{menu.label}</span>
      </NavLink>
    </li>
  );
}

function WorkspaceSwitcher() {
  const session = useSession();
  const { status, workspaces, activeWorkspaceId, workspacesUnavailable, switchState } = session;
  if (status === "loading") {
    return <span className="min-h-8 px-3 py-1 text-muted">Workspace: Loading</span>;
  }
  if (status !== "authenticated" || workspacesUnavailable || workspaces.length === 0) {
    return (
      <button type="button" disabled title="Unavailable: workspaces could not be read" className="min-h-8 rounded-md border border-line px-3 text-muted">
        Workspace: Unavailable
      </button>
    );
  }
  return (
    <label className="flex items-center gap-1 text-xs">
      <span>Workspace</span>
      <select
        value={activeWorkspaceId ?? ""}
        disabled={workspaces.length < 2}
        onChange={(e) => void session.switchWorkspace(e.target.value)}
        className="min-h-8 rounded-md border border-line bg-surface px-2"
      >
        {workspaces.map((w) => (
          <option key={w.id} value={w.id}>
            {w.display_name ?? w.slug}
          </option>
        ))}
      </select>
      {switchState === "not_applied" || switchState === "failed" ? (
        <span role="alert" className="text-danger">
          {switchState === "failed" ? "Workspace switch failed. The current workspace is unchanged" : "The server did not switch workspace. The current workspace is unchanged"}
        </span>
      ) : null}
    </label>
  );
}

function ShellConnection() {
  const { connection } = useSession();
  const snap = useSyncExternalStore(connection.subscribe, connection.getSnapshot);
  return <ConnectionStatus state={snap.state} {...(snap.lastEventAt ? { lastEventAt: snap.lastEventAt } : {})} />;
}

/** Renders the routed page only for an authenticated session. Other states are explicit and never show data. */
function SessionGate() {
  const { status, error, refresh } = useSession();
  if (status === "authenticated") return <Outlet />;
  if (status === "loading") return <LoadingState label="Loading session" />;
  if (status === "unauthenticated") {
    return (
      <section role="alert" data-testid="sign-in-required" className="rounded-md border border-line bg-surface p-6">
        <h1 className="text-2xl font-semibold">Sign in required</h1>
        <p className="mt-2 text-muted">Your session is missing or has ended. No data is shown.</p>
        <a href="/auth/login" className="mt-3 inline-flex min-h-8 items-center rounded-md border border-focus px-3 font-semibold">
          Sign in
        </a>
      </section>
    );
  }
  if (status === "unavailable") return <UnavailableState title="Service unavailable" endpoint="GET /v1/me" error={error} onRetry={refresh} />;
  return <ErrorState requestId={error?.requestId} onRetry={refresh} />;
}

export function AppShell() {
  const { preference, setPreference } = useTheme();
  const [open, setOpen] = useState(() => window.matchMedia("(min-width: 768px)").matches);

  const navigate = useNavigate();
  const [dialog, setDialog] = useState<"palette" | "help" | null>(null);
  const [singleKeys, setSingleKeys] = useState(readSingleKeys);
  const pendingG = useRef<number | null>(null);

  const updateSingleKeys = (v: boolean) => {
    setSingleKeys(v);
    try {
      window.localStorage.setItem(SINGLE_KEYS_STORAGE, v ? "on" : "off");
    } catch {
      /* preference is session-only when storage is unavailable */
    }
  };

  // UI-31: Ctrl/Cmd+K, `?`, `[` and `g` then a letter. Single-character shortcuts are inactive in
  // text fields, while a dialog is open, and when the user has turned them off (WCAG 2.1.4).
  useEffect(() => {
    const clearG = () => {
      if (pendingG.current !== null) window.clearTimeout(pendingG.current);
      pendingG.current = null;
    };
    const onKey = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "k") {
        e.preventDefault();
        clearG();
        setDialog((d) => (d === "palette" ? null : "palette"));
        return;
      }
      if (e.ctrlKey || e.metaKey || e.altKey || isTextTarget(e.target) || dialog !== null || !singleKeys) return;
      if (pendingG.current !== null) {
        const path = GO_TO[e.key];
        clearG();
        if (path) {
          e.preventDefault();
          void navigate(path);
          return;
        }
      }
      if (e.key === "[") setOpen((v) => !v);
      else if (e.key === "?") setDialog("help");
      else if (e.key === "g") pendingG.current = window.setTimeout(clearG, GO_TIMEOUT_MS);
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      clearG();
    };
  }, [dialog, singleKeys, navigate]);

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="skip-link">
        Skip to main content
      </a>
      <header className="console-topbar sticky top-0 z-20 flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2">
        <button
          type="button"
          aria-label="Toggle navigation"
          aria-expanded={open}
          aria-controls="primary-nav"
          title="Toggle navigation ([)"
          onClick={() => setOpen((v) => !v)}
          className="inline-flex min-h-8 min-w-8 items-center justify-center rounded-md border border-line"
        >
          <MenuIcon aria-hidden="true" size={16} />
        </button>
        <Link to="/" className="console-brand">
          <span className="console-brand-mark"><Network aria-hidden="true" size={18} /></span>
          <span>RelayForge</span>
        </Link>
        <WorkspaceSwitcher />
        <button
          type="button"
          onClick={() => setDialog("palette")}
          aria-haspopup="dialog"
          title="Command palette (Ctrl/Cmd+K)"
          className="ml-auto inline-flex min-h-8 items-center gap-2 rounded-md border border-line px-3"
        >
          <Command aria-hidden="true" size={14} />
          <span>Command palette</span>
        </button>
        <button
          type="button"
          disabled
          title="Unavailable: search is not bound yet"
          className="inline-flex min-h-8 items-center gap-2 rounded-md border border-line px-3 text-muted"
        >
          <Search aria-hidden="true" size={14} />
          <span>Search: Unavailable</span>
        </button>
        <button
          type="button"
          onClick={() => setDialog("help")}
          aria-haspopup="dialog"
          title="Keyboard shortcuts (?)"
          className="inline-flex min-h-8 items-center gap-2 rounded-md border border-line px-3"
        >
          <HelpCircle aria-hidden="true" size={14} />
          <span>Shortcuts</span>
        </button>
        <ShellConnection />
        <SessionControl />
        <label className="flex items-center gap-1 text-xs">
          <span>Theme</span>
          <select
            value={preference}
            onChange={(e) => setPreference(e.target.value as ThemePreference)}
            className="min-h-8 rounded-md border border-line bg-surface px-2"
          >
            <option value="system">System</option>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </label>
      </header>
      <div className="flex flex-1">
        {open ? (
          <nav
            id="primary-nav"
            aria-label="Primary"
            className="console-nav w-56 shrink-0 p-3 max-md:absolute max-md:top-14 max-md:bottom-0 max-md:z-10 max-md:overflow-y-auto max-md:shadow-lg"
          >
            <ul className="grid gap-1">
              {MENUS.filter((m) => m.group === "main").map((m) => (
                <NavItem key={m.id} menu={m} />
              ))}
            </ul>
            <hr className="my-3 border-line" />
            <ul className="grid gap-1">
              {MENUS.filter((m) => m.group === "lower").map((m) => (
                <NavItem key={m.id} menu={m} />
              ))}
            </ul>
          </nav>
        ) : null}
        <main id="main" tabIndex={-1} className="min-w-0 flex-1 p-3 sm:p-5 xl:p-8">
          <div className="mx-auto max-w-[1480px]"><SessionGate /></div>
        </main>
      </div>
      {dialog === "palette" ? <CommandPalette onClose={() => setDialog(null)} /> : null}
      {dialog === "help" ? <HelpDialog onClose={() => setDialog(null)} singleKeys={singleKeys} onSingleKeys={updateSingleKeys} /> : null}
    </div>
  );
}
