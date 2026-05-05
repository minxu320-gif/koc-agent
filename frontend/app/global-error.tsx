"use client";

type GlobalErrorProps = {
  error: Error & { digest?: string };
  reset: () => void;
};

export default function GlobalError({ error, reset }: GlobalErrorProps) {
  return (
    <html lang="zh-CN">
      <body className="min-h-screen bg-slate-50">
        <main className="mx-auto flex min-h-screen w-full max-w-2xl items-center justify-center px-6 py-10">
          <section className="w-full rounded-2xl border border-rose-200 bg-white p-6 shadow-sm">
            <h1 className="text-xl font-semibold text-slate-900">应用发生异常</h1>
            <p className="mt-2 text-sm text-slate-600">
              {error.message || "未知错误，请稍后重试。"}
            </p>
            <button
              type="button"
              onClick={reset}
              className="mt-4 rounded-lg bg-slate-900 px-4 py-2 text-sm font-medium text-white hover:bg-slate-700"
            >
              尝试恢复
            </button>
          </section>
        </main>
      </body>
    </html>
  );
}
