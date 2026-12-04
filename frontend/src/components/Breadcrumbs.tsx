import { Link } from "react-router";

export interface Crumb {
  label: string;
  to?: string;
}

/** Breadcrumb trail. The last crumb is the current page. */
export function Breadcrumbs({ items }: { items: readonly Crumb[] }) {
  return (
    <nav aria-label="Breadcrumb" className="mb-2 text-xs text-muted [overflow-wrap:anywhere]">
      <ol className="flex flex-wrap gap-1">
        {items.map((c, i) => {
          const last = i === items.length - 1;
          return (
            <li key={`${i}-${c.label}`} className="flex gap-1" {...(last ? { "aria-current": "page" as const } : {})}>
              {c.to && !last ? (
                <Link to={c.to} className="underline">
                  {c.label}
                </Link>
              ) : (
                <span className={last ? "mono" : ""}>{c.label}</span>
              )}
              {last ? null : <span aria-hidden="true">/</span>}
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
