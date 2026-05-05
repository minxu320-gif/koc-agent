"use client";

interface FloatingResultBarProps {
  status: "idle" | "running" | "completed" | "failed";
}

export function FloatingResultBar({ status }: FloatingResultBarProps) {
  const visible = status === "completed";

  function handleClick() {
    document.getElementById("result-panel")?.scrollIntoView({
      behavior: "smooth",
      block: "start",
    });
  }

  return (
    <div
      className={`fixed top-4 left-1/2 z-50 -translate-x-1/2 transition-all duration-300 ease-out ${
        visible
          ? "pointer-events-auto translate-y-0 opacity-100"
          : "pointer-events-none -translate-y-[10px] opacity-0"
      }`}
      aria-hidden={!visible}
    >
      <button
        type="button"
        onClick={handleClick}
        className="rounded-2xl bg-white px-4 py-2 text-sm font-medium text-slate-800 shadow-sm ring-1 ring-slate-200 transition hover:bg-slate-50"
      >
        ✅ 已生成结果，点击查看
      </button>
    </div>
  );
}

