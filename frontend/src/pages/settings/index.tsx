import { PageHeader } from "../../components/PageHeader";
import { Tabs, type TabItem } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import { AuditTab } from "./AuditTab";
import { MembersTab } from "./MembersTab";
import { ProfileTab } from "./ProfileTab";
import { QuotasTab } from "./QuotasTab";

/** UI-M13. Members, retention and audit tabs are shown only to principals that hold the matching read permission. */
export default function SettingsPage() {
  const { can } = useSession();
  const tabs: TabItem[] = [
    { id: "profile", label: "Profile and preferences", content: <ProfileTab /> },
    ...(can("membership:read") ? [{ id: "members", label: "Members", content: <MembersTab /> }] : []),
    ...(can("workspace:read") ? [{ id: "quotas", label: "Retention and quotas", content: <QuotasTab /> }] : []),
    ...(can("audit:export") ? [{ id: "audit", label: "Audit export", content: <AuditTab /> }] : []),
  ];
  return (
    <>
      <PageHeader
        title="Settings"
        description="Identity, workspace, membership, quotas, retention and audit export."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Settings" }]}
      />
      <Tabs label="Settings sections" items={tabs} />
    </>
  );
}
