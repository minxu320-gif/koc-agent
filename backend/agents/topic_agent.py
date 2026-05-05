"""选题 Agent：基于用户画像输出“增长操盘”视角选题方案。"""
# MODIFIED: 5 条选题；每条仅 title / reason / hook

from __future__ import annotations

from typing import Any

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm


class TopicAgent:
    """内容选题 Agent。"""

    def _build_prompt(self, user_profile: str) -> str:
        profile = user_profile.strip() or "泛内容创作者"
        return f"""
你是一位“AI增长操盘手”，同时具备用户研究、内容策划、分发策略、转化设计能力。
请基于用户画像，输出一份可执行的增长选题方案，目标是提升点击率、完播率、互动率与转化率。

请严格输出 JSON（不要输出解释文字、不要使用 Markdown 代码块），格式如下：
{{
  "profile_analysis": {{
    "core_audience": "核心受众是谁",
    "primary_pain_points": ["痛点1", "痛点2", "痛点3"],
    "content_tone": "建议内容语气风格",
    "growth_goal": "本阶段增长目标"
  }},
  "topics": [
    {{
      "title": "选题标题1",
      "reason": "为什么会火（人群痛点+情绪触发+平台分发逻辑）",
      "hook": "开头吸引点（3秒钩子）"
    }},
    {{ "... 共5条，每条仅含 title / reason / hook" }}
  ],
  "growth_strategies": [
    {{
      "name": "策略名称",
      "action": "具体执行动作",
      "metric": "关注指标（如完播率/互动率/私信率）"
    }},
    {{ "... 共3条" }}
  ]
}}

要求：
1) 必须返回 5 个选题；每个选题对象仅包含 title、reason、hook 三个字段；
2) 必须返回 3 条增长策略；
3) 每个 reason 必须解释“为什么会火”，至少覆盖痛点与分发机制；
4) hook 要短、狠、明确，能直接用于开场；
5) 输出必须中文，且可直接给运营执行。

用户画像：
{profile}
""".strip()

    def _normalize_output(self, data: Any) -> dict[str, Any]:
        """将模型返回规整为固定结构。"""
        if not isinstance(data, dict):
            return {
                "profile_analysis": {
                    "core_audience": "",
                    "primary_pain_points": [],
                    "content_tone": "",
                    "growth_goal": "",
                },
                "topics": [],
                "growth_strategies": [],
            }

        profile_raw = data.get("profile_analysis", {})
        profile_analysis = {
            "core_audience": "",
            "primary_pain_points": [],
            "content_tone": "",
            "growth_goal": "",
        }
        if isinstance(profile_raw, dict):
            points = profile_raw.get("primary_pain_points", [])
            pain_points: list[str] = []
            if isinstance(points, list):
                for item in points:
                    value = str(item).strip()
                    if value:
                        pain_points.append(value)
            profile_analysis = {
                "core_audience": str(profile_raw.get("core_audience", "")).strip(),
                "primary_pain_points": pain_points[:3],
                "content_tone": str(profile_raw.get("content_tone", "")).strip(),
                "growth_goal": str(profile_raw.get("growth_goal", "")).strip(),
            }

        topics_raw = data.get("topics", [])
        topics: list[dict[str, str]] = []
        for item in topics_raw:
            if not isinstance(item, dict):
                continue
            title = str(item.get("title", "")).strip()
            reason = str(item.get("reason", "")).strip()
            hook = str(item.get("hook", "")).strip()
            if title and reason and hook:
                topics.append(
                    {
                        "title": title,
                        "reason": reason,
                        "hook": hook,
                    }
                )

        strategies_raw = data.get("growth_strategies", [])
        growth_strategies: list[dict[str, str]] = []
        for item in strategies_raw:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name", "")).strip()
            action = str(item.get("action", "")).strip()
            metric = str(item.get("metric", "")).strip()
            if name and action and metric:
                growth_strategies.append(
                    {"name": name, "action": action, "metric": metric}
                )

        return {
            "profile_analysis": profile_analysis,
            "topics": topics[:5],
            "growth_strategies": growth_strategies[:3],
        }

    def _fallback_topics(self, user_profile: str) -> dict[str, Any]:
        """当模型输出不可解析时的兜底返回。"""
        profile = user_profile.strip() or "普通用户"
        return {
            "profile_analysis": {
                "core_audience": profile,
                "primary_pain_points": [
                    "不知道从哪里开始，缺少可执行方法",
                    "时间有限，希望低成本拿结果",
                    "害怕做了没效果，缺少正反馈",
                ],
                "content_tone": "专业但口语化，结论前置，强行动感",
                "growth_goal": "提升选题点击率和内容互动率",
            },
            "topics": [
                {
                    "title": f"{profile}最容易踩的3个误区（90%的人中招）",
                    "reason": "误区类内容天然有冲突感，能快速吸引目标人群点击，并触发评论区“我也中招了”的讨论，平台会给更多互动流量。",
                    "hook": "如果你还在这样做，先停下来，这可能正拖慢你的结果。",
                },
                {
                    "title": f"从0到1：{profile}一周执行清单（可直接照抄）",
                    "reason": "模板化清单降低理解成本，用户更容易收藏与转发，收藏率提升会增强平台对内容实用价值的判断。",
                    "hook": "给你一份7天就能执行的清单，今天开始直接套用。",
                },
                {
                    "title": f"{profile}真实案例拆解：一个小改动带来明显提升",
                    "reason": "案例内容具备可信度和代入感，更容易拉高完播率；结果对比能激发用户咨询和私信转化。",
                    "hook": "同样的基础条件，他只改了这一点，结果完全不一样。",
                },
                {
                    "title": f"别再盲发了：{profile}选题前先回答这5个问题",
                    "reason": "自检型结构让用户对号入座，停留与评论意愿更高；平台对“可参与”的内容更易二次分发。",
                    "hook": "发内容前花30秒过一遍这5个问题，能少踩一半坑。",
                },
                {
                    "title": f"{profile}爆款内容都在用的「反差叙事」模板（附套用句式）",
                    "reason": "反差制造信息缺口，提升前3秒留存；模板降低创作门槛，利于收藏与跟拍传播。",
                    "hook": "你以为要拼命堆量，其实高手都在用这一句开场。",
                },
            ],
            "growth_strategies": [
                {
                    "name": "钩子AB测试",
                    "action": "同一选题制作2个不同开头版本，连续2天测试点击率与3秒留存。",
                    "metric": "点击率、3秒留存率",
                },
                {
                    "name": "高互动评论模板",
                    "action": "每条内容固定加入一个二选一问题，引导用户表达立场并形成讨论。",
                    "metric": "评论率、互动率",
                },
                {
                    "name": "系列化连载",
                    "action": "把单条内容拆成3期系列，在结尾预告下一期，提升关注与回访。",
                    "metric": "关注转化率、复看率",
                },
            ],
        }

    def generate_topics(self, user_profile: str) -> dict[str, Any]:
        """根据用户画像生成“选题+策略+画像分析”方案。"""
        prompt = self._build_prompt(user_profile)
        raw = call_llm(
            prompt,
            system="你是资深内容增长策略专家，输出必须是严格 JSON，禁止附加解释文本。",
        )

        parsed = parse_llm_json(raw)
        if parsed is not None:
            normalized = self._normalize_output(parsed)
            if (
                len(normalized["topics"]) == 5
                and len(normalized["growth_strategies"]) == 3
            ):
                return normalized

        return self._fallback_topics(user_profile)


def generate_topic_suggestions(user_profile: str) -> dict[str, Any]:
    """便捷函数：直接生成选题建议。"""
    agent = TopicAgent()
    return agent.generate_topics(user_profile)

