import { Link, useParams } from "react-router";
import { NotConnectedState } from "../components/PageState";
import { menuById, type MenuId } from "../routes/menus";

/**
 * Route placeholder for a menu whose endpoints are not bound yet. It renders breadcrumbs, one h1
 * and an honest not-connected state. It contains no data of any kind (UI-01).
 */
export default function MenuPage({ id }: { id: MenuId }) {
  const menu = menuById(id);
  const { id: resourceId } = useParams();
  return (
    <>
      <nav aria-label="Breadcrumb" className="text-xs text-muted">
        <ol className="flex gap-1">
          <li>
            <Link to="/" className="underline">
              RelayForge
            </Link>
          </li>
          <li aria-hidden="true">/</li>
          <li aria-current={resourceId ? undefined : "page"}>{menu.label}</li>
          {resourceId ? (
            <>
              <li aria-hidden="true">/</li>
              <li aria-current="page" className="mono">
                {resourceId}
              </li>
            </>
          ) : null}
        </ol>
      </nav>
      <h1 className="mt-2 mb-4 text-2xl font-semibold">{menu.label}</h1>
      <NotConnectedState purpose={menu.purpose} dataSources={menu.dataSources} tier={menu.tier} />
    </>
  );
}
