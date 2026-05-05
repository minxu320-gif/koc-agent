"""Tool registry for agent-side tool invocation."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import threading
from typing import Any

from memory.service import build_importance_score, write_memory
from observability.system_observability import log_tool_call


@dataclass
class ToolResult:
    ok: bool
    tool_name: str
    data: dict[str, Any]
    error: str = ""
    executed_at: str = datetime.now(timezone.utc).isoformat()

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "tool_name": self.tool_name,
            "data": self.data,
            "error": self.error,
            "executed_at": self.executed_at,
        }


class BaseTool:
    name = "base_tool"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        raise NotImplementedError


class TrendSearchTool(BaseTool):
    name = "trend_search"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        keyword = str(input_data.get("keyword", "")).strip()
        data = {
            "keyword": keyword,
            "trends": [
                {"topic": f"{keyword} 新手避坑", "heat": 0.82},
                {"topic": f"{keyword} 实测对比", "heat": 0.77},
            ],
            "source": "mock_trend_engine",
        }
        return ToolResult(ok=True, tool_name=self.name, data=data)


class ContentScoringTool(BaseTool):
    name = "content_score"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        content = str(input_data.get("content", ""))
        length_score = min(1.0, len(content) / 300.0)
        hook_score = 0.85 if any(token in content for token in ["为什么", "结果", "你知道吗", "别再"]) else 0.55
        total = round((length_score * 0.4 + hook_score * 0.6), 3)
        data = {
            "total_score": total,
            "breakdown": {
                "length_score": round(length_score, 3),
                "hook_score": round(hook_score, 3),
            },
        }
        return ToolResult(ok=True, tool_name=self.name, data=data)


class ImageGenerationTool(BaseTool):
    name = "image_gen"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        prompt = str(input_data.get("prompt", "")).strip()
        style = str(input_data.get("style", "clean")).strip()
        data = {
            "prompt": prompt,
            "style": style,
            "status": "queued",
            "asset_id": f"img_{abs(hash((prompt, style))) % 1000000}",
        }
        return ToolResult(ok=True, tool_name=self.name, data=data)


class HashtagTool(BaseTool):
    name = "hashtag_optimizer"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        topic = str(input_data.get("topic", "")).strip()
        seed_tags = input_data.get("tags", [])
        tags = [str(tag).strip().replace("#", "") for tag in seed_tags if str(tag).strip()]
        if not tags:
            tags = [topic, "干货", "经验分享", "实用技巧", "内容运营"]
        optimized = [f"#{tag}" for tag in tags[:8]]
        data = {"topic": topic, "hashtags": optimized}
        return ToolResult(ok=True, tool_name=self.name, data=data)


class PlatformAnalyticsTool(BaseTool):
    name = "platform_analysis"

    async def run(self, input_data: dict[str, Any]) -> ToolResult:
        platform = str(input_data.get("platform", "xiaohongshu")).strip().lower()
        data = {
            "platform": platform,
            "best_post_windows": ["12:00-13:30", "19:30-22:00"],
            "interaction_tips": [
                "首句结果前置，提升停留",
                "结尾二选一提问，提升评论率",
            ],
        }
        return ToolResult(ok=True, tool_name=self.name, data=data)


tool_registry: dict[str, BaseTool] = {
    "trend_search": TrendSearchTool(),
    "content_score": ContentScoringTool(),
    "image_gen": ImageGenerationTool(),
    "hashtag_optimizer": HashtagTool(),
    "platform_analysis": PlatformAnalyticsTool(),
}


async def call_tool(tool_name: str, input_data: dict[str, Any]) -> dict[str, Any]:
    tool = tool_registry.get(tool_name)
    if tool is None:
        return ToolResult(
            ok=False,
            tool_name=tool_name,
            data={},
            error=f"tool not found: {tool_name}",
        ).to_dict()
    result = (await tool.run(input_data)).to_dict()
    log_tool_call(
        {
            "tool_name": tool_name,
            "ok": bool(result.get("ok")),
            "input_keys": sorted(list(input_data.keys())),
        }
    )

    # Tool output -> Memory
    user_id = str(input_data.get("user_id", "anonymous")).strip() or "anonymous"
    write_memory(
        user_id=user_id,
        memory_type="semantic",
        content=f"tool_output {tool_name} {str(result.get('data', {}))[:220]}",
        tags=["tool_output", tool_name],
        importance_score=build_importance_score(engagement=0.3, recency=1.0, success_rate=1.0 if result.get("ok") else 0.0),
        context={"stage": "content_generation"},
    )
    return result


def run_tool(tool_name: str, input_data: dict[str, Any]) -> dict[str, Any]:
    """Sync helper for legacy callsites."""
    result_holder: dict[str, Any] = {}
    error_holder: dict[str, Exception] = {}

    def _runner() -> None:
        loop = asyncio.new_event_loop()
        try:
            asyncio.set_event_loop(loop)
            result_holder["result"] = loop.run_until_complete(call_tool(tool_name, input_data))
        except Exception as exc:  # pragma: no cover
            error_holder["error"] = exc
        finally:
            loop.close()
            asyncio.set_event_loop(None)

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join()
    if "error" in error_holder:
        raise error_holder["error"]
    return result_holder.get("result", {})

