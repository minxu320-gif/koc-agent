"use client";

import { FormEvent, useState } from "react";

interface WorkflowInputProps {
  loading: boolean;
  onSubmit: (query: string) => void;
}

export function WorkflowInput({ loading, onSubmit }: WorkflowInputProps) {
  const [query, setQuery] = useState("帮我做一个小红书爆款内容");

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const value = query.trim();
    if (!value || loading) {
      return;
    }
    onSubmit(value);
  }

  return (
    <form
      onSubmit={handleSubmit}
      className="space-y-4 rounded-2xl border border-slate-200 bg-white p-5 shadow-sm transition duration-200 hover:shadow-md"
    >
      <label htmlFor="workflow-query" className="text-sm font-medium text-slate-700">
        输入 Query
      </label>
      <textarea
        id="workflow-query"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        placeholder="例如：帮我做一个小红书爆款内容"
        className="min-h-24 w-full resize-y rounded-xl bg-slate-50 px-3 py-2 text-sm text-slate-800 outline-none ring-1 ring-slate-200 transition duration-200 focus:ring-2 focus:ring-indigo-300"
      />
      <button
        type="submit"
        disabled={loading || query.trim().length === 0}
        className="inline-flex items-center rounded-xl bg-indigo-600 px-4 py-2 text-sm font-medium text-white transition duration-200 hover:bg-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
      >
        {loading ? "执行中..." : "启动 Workflow"}
      </button>
    </form>
  );
}
