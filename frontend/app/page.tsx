import Link from "next/link";

export default function Home() {
  return (
    <main className="relative flex min-h-screen w-full items-center justify-center bg-gradient-to-br from-gray-50 via-white to-indigo-50 px-6 py-10">
      <nav className="absolute right-8 top-7 flex items-center gap-5 text-sm font-medium text-slate-500">
        <Link href="/workflow/topic" className="transition hover:text-slate-900">
          Workflow
        </Link>
        <span className="cursor-default transition hover:text-slate-900">Docs</span>
      </nav>

      <section className="w-full max-w-2xl rounded-3xl border border-slate-200/80 bg-white/90 p-10 text-center shadow-sm backdrop-blur">
        <h1 className="text-5xl font-bold tracking-[0.04em] text-slate-900 md:text-6xl">
          KOC Agent
        </h1>
        <p className="mt-4 text-lg font-medium text-slate-700">AI内容增长操盘手</p>
        <p className="mx-auto mt-3 max-w-xl text-sm leading-6 text-slate-500">
          输入一句话，AI自动完成选题→内容→复盘
        </p>

        <div className="mt-8">
          <Link
            href="/workflow/topic"
            className="inline-flex transform items-center justify-center rounded-2xl bg-slate-900 px-8 py-4 text-base font-semibold text-white shadow-lg transition duration-300 ease-out hover:scale-105 hover:bg-slate-800 hover:shadow-xl"
          >
            进入AI增长工作流
          </Link>
        </div>
      </section>
    </main>
  );
}
