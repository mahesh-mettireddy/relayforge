import { PageHeader } from "../../components/PageHeader";
import { Tabs } from "../../components/Tabs";
import { ActivationPanel } from "./activations";
import { EffectivePermissions, GrantPanel, MembershipPanel } from "./access";
import { PolicyPanel } from "./policies";

export default function GovernancePage() {
  return (
    <>
      <PageHeader
        title="Governance Center"
        description="Policies, privacy, access and activations. Every change creates a new revision or is confirmed first, and the screen shows the server read-back, never a guess."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Governance Center" }]}
      />
      <Tabs
        label="Governance sections"
        items={[
          { id: "policies", label: "Policies", content: <PolicyPanel kind="policy" /> },
          {
            id: "access",
            label: "Grants and memberships",
            content: (
              <>
                <h2 className="mb-2 text-lg font-semibold">Memberships</h2>
                <MembershipPanel />
                <h2 className="mt-6 mb-2 text-lg font-semibold">Grants</h2>
                <GrantPanel />
                <EffectivePermissions />
              </>
            ),
          },
          { id: "privacy", label: "Privacy", content: <PolicyPanel kind="privacy" /> },
          { id: "activations", label: "Activations", content: <ActivationPanel /> },
        ]}
      />
      <p className="mt-6 text-sm text-muted">Outcome preview (allow, deny, approval) is UNAVAILABLE: the contract has no endpoint for it.</p>
    </>
  );
}
