import { useId, useMemo, useState } from "react";
import { useNavigate } from "react-router";
import { MENUS } from "../routes/menus";
import { Dialog } from "./Dialog";

/**
 * UI-27: navigation targets only. Resource search is not built because no search endpoint exists
 * (OI-UI-06) and no list endpoint is bound yet.
 */
export function CommandPalette({ onClose }: { onClose: () => void }) {
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const navigate = useNavigate();
  const titleId = useId();
  const listId = useId();

  const results = useMemo(() => {
    const q = query.trim().toLowerCase();
    return MENUS.filter((m) => q === "" || m.label.toLowerCase().includes(q));
  }, [query]);
  const index = Math.min(active, Math.max(results.length - 1, 0));

  const go = (path: string) => {
    onClose();
    void navigate(path);
  };

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive(results.length ? (index + 1) % results.length : 0);
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive(results.length ? (index - 1 + results.length) % results.length : 0);
    } else if (e.key === "Enter") {
      const target = results[index];
      if (target) {
        e.preventDefault();
        go(target.path);
      }
    }
  };

  return (
    <Dialog titleId={titleId} onClose={onClose}>
      <h2 id={titleId} className="text-base font-semibold">
        Command palette
      </h2>
      <input
        data-autofocus
        type="text"
        role="combobox"
        aria-expanded="true"
        aria-controls={listId}
        aria-activedescendant={results[index] ? `${listId}-${results[index].id}` : undefined}
        aria-label="Go to"
        placeholder="Go to a page"
        autoComplete="off"
        value={query}
        onChange={(e) => {
          setQuery(e.target.value);
          setActive(0);
        }}
        onKeyDown={onKeyDown}
        className="mt-3 min-h-8 w-full rounded-md border border-line bg-surface px-3"
      />
      <ul id={listId} role="listbox" aria-label="Pages" className="mt-2 grid max-h-80 gap-1 overflow-auto">
        {results.map((m, i) => (
          // Keyboard users select with ArrowUp/ArrowDown and Enter in the combobox input (listbox pattern).
          // eslint-disable-next-line jsx-a11y/click-events-have-key-events
          <li
            key={m.id}
            id={`${listId}-${m.id}`}
            role="option"
            aria-selected={i === index}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => go(m.path)}
            className={`flex min-h-8 cursor-pointer items-center gap-2 rounded-md border px-3 py-1 ${
              i === index ? "border-focus bg-raised font-semibold" : "border-transparent"
            }`}
          >
            <m.icon aria-hidden="true" size={16} />
            <span>{m.label}</span>
          </li>
        ))}
      </ul>
      {results.length === 0 ? <p role="status" className="mt-2 text-muted">No matching page.</p> : null}
      <p className="mt-3 text-xs text-muted">Navigation only. Resource search is not connected.</p>
    </Dialog>
  );
}
