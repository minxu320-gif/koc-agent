import WorkflowPhaseProgressNav from "../components/WorkflowPhaseProgressNav";

export default function WorkflowLayout({ children }: { children: React.ReactNode }) {
  return (
    <>
      {children}
      <footer className="mx-auto mt-12 w-full max-w-7xl border-t border-slate-200/80 bg-slate-50/95 px-6 py-4 backdrop-blur supports-[backdrop-filter]:bg-slate-50/85">
        <WorkflowPhaseProgressNav />
      </footer>
    </>
  );
}
