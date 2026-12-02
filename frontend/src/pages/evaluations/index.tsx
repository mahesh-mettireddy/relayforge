import { useSearchParams } from "react-router";
import { PageHeader } from "../../components/PageHeader";
import { ForbiddenState } from "../../components/PageState";
import { Tabs, type TabItem } from "../../components/Tabs";
import { useSession } from "../../session/SessionProvider";
import { DatasetsTab } from "./DatasetsTab";
import { FeedbackTab } from "./FeedbackTab";
import { ReportTab } from "./ReportTab";
import { RunsTab } from "./RunsTab";

/** UI-M10. The selected tab and run live in the URL so a report can be linked. */
export default function EvaluationsPage() {
  const { can } = useSession();
  const [params, setParams] = useSearchParams();
  const run = params.get("run") ?? undefined;
  const tab = params.get("tab") ?? "datasets";
  const set = (next: { tab?: string; run?: string | undefined }) => {
    const p = new URLSearchParams(params);
    if (next.tab) p.set("tab", next.tab);
    if (next.run !== undefined) p.set("run", next.run);
    setParams(p);
  };
  const open = (id: string) => set({ tab: "report", run: id });

  const tabs: TabItem[] = [
    ...(can("eval:read")
      ? [
          { id: "datasets", label: "Datasets", content: <DatasetsTab onOpenReport={open} /> },
          { id: "runs", label: "Runs", content: <RunsTab onOpenReport={open} /> },
          { id: "report", label: "Report", content: <ReportTab runId={run} onSelectRun={open} /> },
        ]
      : []),
    ...(can("feedback:read") ? [{ id: "feedback", label: "Feedback", content: <FeedbackTab /> }] : []),
  ];
  return (
    <>
      <PageHeader
        title="Evaluation Lab"
        description="Measured evaluation results. INCONCLUSIVE, ERROR, SKIPPED and UNKNOWN are never shown as success."
        breadcrumbs={[{ label: "RelayForge", to: "/" }, { label: "Evaluation Lab" }]}
      />
      {tabs.length === 0 ? <ForbiddenState /> : <Tabs label="Evaluation sections" items={tabs} value={tabs.some((t) => t.id === tab) ? tab : tabs[0]!.id} onValueChange={(t) => set({ tab: t })} />}
    </>
  );
}
