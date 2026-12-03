import { useParams } from "react-router";
import { PageHeader } from "../components/PageHeader";
import { NotConnectedState } from "../components/PageState";
import { menuById, type MenuId } from "../routes/menus";

/**
 * Honest placeholder for a menu whose page is not built yet. It renders breadcrumbs, one h1 and a
 * not-connected state. It contains no data of any kind (UI-01).
 */
export default function MenuPage({ id }: { id: MenuId }) {
  const menu = menuById(id);
  const { id: resourceId } = useParams();
  return (
    <>
      <PageHeader
        title={menu.label}
        breadcrumbs={[
          { label: "RelayForge", to: "/" },
          { label: menu.label, ...(resourceId ? { to: menu.path } : {}) },
          ...(resourceId ? [{ label: resourceId }] : []),
        ]}
      />
      <NotConnectedState purpose={menu.purpose} dataSources={menu.dataSources} tier={menu.tier} />
    </>
  );
}
