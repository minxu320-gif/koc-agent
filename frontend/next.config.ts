import type { NextConfig } from "next";

/**
 * 浏览器侧 API 调用约定：
 * - **工作流 / SSE / Trending Radar**：使用 **`NEXT_PUBLIC_API_URL`** 直连后端（见各组件 `resolveApiBase()`），
 *   避免 Next dev/prod 对 **`/api/*` 的 rewrite 代理**承载 **30s+ LLM**，引发 socket hang up / ECONNRESET。
 *
 * 不再默认启用全局 `/api` → backend 的 rewrites；若本地确有同源 `/api` 需求，可在下方按需开启并仅限短请求路径。
 */
const nextConfig: NextConfig = {
  async rewrites() {
    return [];
  },
};

export default nextConfig;
