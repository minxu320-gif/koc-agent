import TrendingRadarPanel from "../../components/TrendingRadarPanel";
import WorkflowStickyHeader from "../workflow-sticky-header";

export default function WorkflowTopicPage() {
  return (
    <main className="mx-auto min-h-screen w-full max-w-7xl bg-slate-50 px-6 py-5 [background-image:radial-gradient(circle_at_center,rgb(148_163_184/0.28)_1px,transparent_1px)] [background-size:1.25rem_1.25rem]">
      <WorkflowStickyHeader />

      <div className="mx-auto w-full max-w-7xl rounded-2xl border border-slate-200 bg-white px-5 py-4 shadow-sm sm:px-6 sm:py-5">
        <TrendingRadarPanel />
      </div>
    </main>
  );
}
