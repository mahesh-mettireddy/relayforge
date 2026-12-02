import { Menu as MenuIcon, Search } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, NavLink, Outlet } from "react-router";
import { MENUS, type MenuDef } from "../routes/menus";
import { useTheme, type ThemePreference } from "../theme/theme";
import { ConnectionStatus } from "./ConnectionStatus";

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
            isActive ? "border border-focus bg-raised font-semibold" : "border border-transparent hover:bg-raised"
          }`
        }
      >
        <Icon aria-hidden="true" size={16} />
        <span>{menu.label}</span>
      </NavLink>
    </li>
  );
}

export function AppShell() {
  const { preference, setPreference } = useTheme();
  const [open, setOpen] = useState(() => window.matchMedia("(min-width: 768px)").matches);

  // UI-31: `[` toggles the sidebar. Single-character shortcuts are inactive in text fields.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "[" && !e.ctrlKey && !e.metaKey && !e.altKey && !isTextTarget(e.target)) setOpen((v) => !v);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="flex min-h-screen flex-col">
      <a href="#main" className="skip-link">
        Skip to main content
      </a>
      <header className="sticky top-0 z-20 flex flex-wrap items-center gap-3 border-b border-line bg-surface px-4 py-2">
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
        <Link to="/" className="font-semibold">
          RelayForge
        </Link>
        <button
          type="button"
          disabled
          title="Unavailable: the workspaces endpoint is not bound yet"
          className="min-h-8 rounded-md border border-line px-3 text-muted"
        >
          Workspace: Unavailable
        </button>
        <button
          type="button"
          disabled
          title="Unavailable: search is not bound yet"
          className="ml-auto inline-flex min-h-8 items-center gap-2 rounded-md border border-line px-3 text-muted"
        >
          <Search aria-hidden="true" size={14} />
          <span>Search: Unavailable</span>
        </button>
        <ConnectionStatus />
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
            className="w-56 shrink-0 border-r border-line bg-surface p-3 max-md:absolute max-md:top-14 max-md:bottom-0 max-md:z-10 max-md:shadow-lg"
          >
            <ul className="grid gap-1">
              {MENUS.filter((m) => m.group === "main").map((m) => (
                <NavItem key={m.id} menu={m} />
              ))}
            </ul>
            <hr className="my-3 border-line" />
            <p className="px-3 pb-1 text-xs text-muted">Active run: none</p>
            <ul className="grid gap-1">
              {MENUS.filter((m) => m.group === "lower").map((m) => (
                <NavItem key={m.id} menu={m} />
              ))}
            </ul>
          </nav>
        ) : null}
        <main id="main" tabIndex={-1} className="min-w-0 flex-1 p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
