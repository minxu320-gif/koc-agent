"""内容生成 Agent：基于选题生成可发布内容草稿。"""

from __future__ import annotations

from typing import Any

from evolution.engine import _build_strategy_used_text
from evolution.policy_engine import select_strategy
from evolution.strategy_memory import get_strategy_memory
from memory.service import build_importance_score, retrieve_memory, write_memory
from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm
from tools.registry import run_tool


class ContentAgent:
    """将选题转为小红书/抖音风格内容。"""

    def _build_prompt(
        self,
        topic_title: str,
        memory_hint: str = "",
        strategy_hint: str = "",
        strategy_pattern: dict[str, Any] | None = None,
    ) -> str:
        title = topic_title.strip() or "提升效率的实用技巧"
        memory_block = f"\n历史偏好与成功模式参考：\n{memory_hint}\n" if memory_hint else ""
        pattern = strategy_pattern if isinstance(strategy_pattern, dict) else {}
        hook_type = str(pattern.get("hook_type", "")).strip()
        emotion = str(pattern.get("emotion", "")).strip()
        topic_category = str(pattern.get("topic_category", "")).strip()
        strategy_block = ""
        if strategy_hint or hook_type or emotion or topic_category:
            strategy_block = (
                "\n策略系统指令（必须执行）：\n"
                f"- 策略提示：{strategy_hint or '优先提升开头吸引力与互动引导'}\n"
                f"- 钩子类型：{hook_type or 'generic_hook'}\n"
                f"- 情绪基调：{emotion or 'neutral'}\n"
                f"- 话题类目：{topic_category or 'general'}\n"
            )
        return f"""
你是一名短内容增长与文案专家，熟悉小红书与抖音的爆款内容结构。
请围绕给定选题，产出“可直接发布/拍摄”的内容草稿。
{memory_block}
{strategy_block}

请严格输出 JSON（不要输出解释文字、不要输出 Markdown 代码块），格式如下：
{{
  "title": "优化后的爆款标题",
  "script": "完整脚本（适合口播/图文，包含开头钩子-核心内容-结尾引导）",
  "tags": ["标签1", "标签2", "标签3", "标签4", "标签5"]
}}

写作要求：
1) 语言要口语化、有节奏，符合小红书/抖音风格；
2) 开头 1-2 句必须有强钩子（冲突/反常识/结果前置）；
3) 中段给出清晰步骤或要点，尽量可执行；
4) 结尾带行动引导（评论/收藏/关注）；
5) tags 为 3-7 个，使用中文标签词，不要带 #。

输入选题：
{title}
""".strip()

    def _normalize_content(self, data: Any) -> dict[str, Any]:
        if not isinstance(data, dict):
            return {"title": "", "script": "", "tags": []}

        title = str(data.get("title", "")).strip()
        script = str(data.get("script", "")).strip()
        tags_raw = data.get("tags", [])

        tags: list[str] = []
        if isinstance(tags_raw, list):
            for item in tags_raw:
                tag = str(item).strip()
                if tag:
                    tags.append(tag)

        return {
            "title": title,
            "script": script,
            "tags": tags[:7],
        }

    def _fallback_content(self, topic_title: str) -> dict[str, Any]:
        topic = topic_title.strip() or "提升效率的实用技巧"
        return {
            "title": f"{topic}：普通人今天就能用的3步法",
            "script": (
                "你是不是也有这种感觉：每天很忙，但结果不明显？\n"
                f"今天用 60 秒讲清楚《{topic}》最实用的三步。\n"
                "第一步，先删减：把不产生结果的动作先停掉。\n"
                "第二步，再聚焦：只保留最关键的一个目标。\n"
                "第三步，做复盘：每天花 5 分钟记录哪里做对了。\n"
                "照这三步执行一周，你会明显感觉更稳、更快。\n"
                "如果你想要我把这套方法做成可直接打印的清单，评论区打“清单”。"
            ),
            "tags": ["效率提升", "干货分享", "自我成长", "执行力", "经验分享"],
        }

    def _build_strategy_memory_hint(self, user_id: str, selected_strategy: str) -> str:
        rows = get_strategy_memory().list_by_user(user_id)
        matched = [row for row in rows if str(row.get("strategy_id", "")) == selected_strategy]
        if not matched:
            return ""
        top = matched[0]
        pattern = top.get("pattern", {}) if isinstance(top.get("pattern", {}), dict) else {}
        perf = top.get("performance", {}) if isinstance(top.get("performance", {}), dict) else {}
        return (
            "策略记忆参考："
            f"hook_type={pattern.get('hook_type', '')}, "
            f"emotion={pattern.get('emotion', '')}, "
            f"topic_category={pattern.get('topic_category', '')}, "
            f"avg_score={perf.get('avg_score', 0.0)}, "
            f"success_rate={perf.get('success_rate', 0.0)}"
        )

    def generate_content(
        self,
        topic_title: str,
        user_id: str = "anonymous",
        strategy: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """根据选题生成结构化内容。"""
        # 必须在生成前选择策略（探索/利用）
        selected_strategy = strategy if isinstance(strategy, dict) and strategy else select_strategy(
            user_id=user_id,
            route="content",
            query=topic_title,
        )
        trend_result = run_tool("trend_search", {"keyword": topic_title, "user_id": user_id})
        memory_ctx = retrieve_memory(user_id=user_id, query_context=topic_title)
        pref_texts = [
            str(item.get("content", "")).strip()
            for item in memory_ctx.get("user_preferences", [])
            if isinstance(item, dict)
        ]
        success_texts = [
            str(item.get("content", "")).strip()
            for item in memory_ctx.get("success_strategy_patterns", [])
            if isinstance(item, dict)
        ]
        similar_history = [
            str(item.get("content", "")).strip()
            for item in memory_ctx.get("similar_history_content", [])
            if isinstance(item, dict)
        ]
        trend_texts = []
        if trend_result.get("ok"):
            trend_items = trend_result.get("data", {}).get("trends", [])
            if isinstance(trend_items, list):
                trend_texts = [str(item.get("topic", "")).strip() for item in trend_items if isinstance(item, dict)]
        strategy_id = str(selected_strategy.get("selected_strategy", "")).strip()
        strategy_memory_hint = self._build_strategy_memory_hint(user_id=user_id, selected_strategy=strategy_id)
        memory_hint = "\n".join((pref_texts + success_texts + trend_texts + [strategy_memory_hint])[:7]).strip()
        prompt = self._build_prompt(
            topic_title,
            memory_hint=memory_hint,
            strategy_hint=str(selected_strategy.get("planner_hint", "")).strip(),
            strategy_pattern=selected_strategy.get("pattern", {}),
        )
        raw = call_llm(
            prompt,
            system="你是短视频与图文内容总编，输出必须是严格 JSON，禁止附加解释文本。",
        )

        parsed = parse_llm_json(raw)
        if parsed is not None:
            normalized = self._normalize_content(parsed)
            if normalized["title"] and normalized["script"] and normalized["tags"]:
                hashtag_result = run_tool(
                    "hashtag_optimizer",
                    {"topic": normalized["title"], "tags": normalized["tags"], "user_id": user_id},
                )
                if hashtag_result.get("ok"):
                    optimized_tags = hashtag_result.get("data", {}).get("hashtags", [])
                    if isinstance(optimized_tags, list) and optimized_tags:
                        normalized["tags"] = [tag.replace("#", "") for tag in optimized_tags]
                normalized["strategy"] = {
                    "selected_strategy": strategy_id,
                    "selection_mode": str(selected_strategy.get("selection_mode", "")).strip(),
                    "pattern": selected_strategy.get("pattern", {}),
                }
                normalized["explainability"] = {
                    "strategy_source": "policy_decision",
                    "strategy_used": _build_strategy_used_text(selected_strategy),
                    "memory_hits": {
                        "user_preferences": len(pref_texts),
                        "success_patterns": len(success_texts),
                        "similar_history": len(similar_history),
                        "trend_signals": len(trend_texts),
                    },
                }
                write_memory(
                    user_id=user_id,
                    memory_type="long_term",
                    content=f"viral_content_candidate title={normalized['title'][:80]}",
                    tags=["viral_content", "content_generation", "success"],
                    importance_score=build_importance_score(engagement=0.8, recency=1.0, success_rate=0.9),
                    context={"stage": "content_generation"},
                )
                return normalized

        return self._fallback_content(topic_title)


def generate_content_by_topic(topic_title: str, user_id: str = "anonymous") -> dict[str, Any]:
    """便捷函数：直接根据选题生成内容。"""
    agent = ContentAgent()
    return agent.generate_content(topic_title, user_id=user_id)

