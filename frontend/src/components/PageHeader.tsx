import { Link } from "react-router";

export interface Crumb {
  label: string;
  to?: string;
  mono?: boolean;
}

export function PageHeader({ crumbs, title }: { crumbs: Crumb[]; title: string }) {
  return (
    <>
      <nav aria-label="Breadcrumb" className="text-xs text-muted">
        <ol className="flex flex-wrap gap-1">
          <li>
            <Link to="/" className="underline">RelayForge</Link>
          </li>
          {crumbs.map((c, i) => (
            <li key={`${c.label}-${i}`} className="flex gap-1" aria-current={i === crumbs.length - 1 ? "page" : undefined}>
              <span aria-hidden="true">/</span>
              {c.to && i < crumbs.length - 1 ? <Link to={c.to} className="underline">{c.label}</Link> : <span className={c.mono ? "mono" : undefined}>{c.label}</span>}
            </li>
          ))}
        </ol>
      </nav>
      <h1 className="mt-2 mb-4 text-2xl font-semibold">{title}</h1>
    </>
  );
}
