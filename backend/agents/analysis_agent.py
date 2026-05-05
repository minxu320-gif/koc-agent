"""内容复盘 Agent：基于基础数据给出诊断与优化建议。"""

from __future__ import annotations

from services.llm.json_parser import parse_llm_json
from services.llm_service import call_llm


class AnalysisAgent:
    """模拟数据分析专家进行内容复盘。"""

    def _safe_div(self, numerator: float, denominator: float) -> float:
        return numerator / denominator if denominator > 0 else 0.0

    def analyze(
        self,
        views: int,
        likes: int,
        comments: int,
    ) -> dict[str, list[str]]:
        """输入播放/点赞/评论，输出复盘结论与优化建议。"""
        views = max(0, int(views))
        likes = max(0, int(likes))
        comments = max(0, int(comments))

        like_rate = self._safe_div(likes, views)
        comment_rate = self._safe_div(comments, views)
        engagement_rate = self._safe_div(likes + comments, views)
        llm_result = self._analyze_by_llm(
            views=views,
            likes=likes,
            comments=comments,
            like_rate=like_rate,
            comment_rate=comment_rate,
            engagement_rate=engagement_rate,
        )
        if llm_result is not None:
            return llm_result

        is_high_distribution = views >= 10000
        is_strong_engagement = engagement_rate >= 0.06
        is_weak_engagement = engagement_rate < 0.03

        analysis: list[str] = []
        suggestions: list[str] = []

        # 分析1：分发层
        if is_high_distribution:
            analysis.append(
                f"播放量达到 {views}，说明内容通过了首轮分发门槛，平台愿意给到更大曝光。"
            )
        else:
            analysis.append(
                f"播放量为 {views}，首轮分发偏弱，核心问题更可能出现在前3秒吸引力和点击意愿。"
            )

        # 分析2：互动层
        if is_strong_engagement:
            analysis.append(
                f"互动率约为 {engagement_rate:.2%}（点赞率 {like_rate:.2%}，评论率 {comment_rate:.2%}），用户反馈积极。"
            )
        elif is_weak_engagement:
            analysis.append(
                f"互动率约为 {engagement_rate:.2%}，偏低，说明内容要么共鸣不足，要么可执行价值不够明确。"
            )
        else:
            analysis.append(
                f"互动率约为 {engagement_rate:.2%}，处于中等区间，具备基础吸引力但还未形成明显传播势能。"
            )

        # 分析3：评论层（讨论度）
        if comment_rate >= 0.01:
            analysis.append(
                f"评论率 {comment_rate:.2%} 表现不错，内容有观点性或争议点，具备进一步破圈潜力。"
            )
        else:
            analysis.append(
                f"评论率 {comment_rate:.2%} 偏低，讨论氛围不足，用户更像“看过即走”，不利于二次推荐。"
            )

        # 建议1：优化开头与标题
        suggestions.append(
            "优化前3秒钩子与封面标题：用“结果前置 + 反常识冲突”快速交代看完能获得什么。"
        )

        # 建议2：增强中段可执行性
        suggestions.append(
            "中段采用“3步法/清单法”结构，减少空泛表述，增加可复制细节，提高收藏与点赞概率。"
        )

        # 建议3：提高评论触发
        if comment_rate < 0.01:
            suggestions.append(
                "结尾增加明确互动指令：给二选一问题或场景投票，引导用户表达立场，提升评论率。"
            )
        else:
            suggestions.append(
                "保留当前讨论点，并在结尾补充“你的做法是什么？”这类开放问题，放大评论区对话。"
            )

        return {
            "analysis": analysis[:3],
            "suggestions": suggestions[:3],
        }

    def _analyze_by_llm(
        self,
        views: int,
        likes: int,
        comments: int,
        like_rate: float,
        comment_rate: float,
        engagement_rate: float,
    ) -> dict[str, list[str]] | None:
        prompt = f"""
你是一位资深内容增长分析师。请基于以下数据，输出结构化复盘：

播放量: {views}
点赞数: {likes}
评论数: {comments}
点赞率: {like_rate:.2%}
评论率: {comment_rate:.2%}
互动率: {engagement_rate:.2%}

请仅输出 JSON：
{{
  "analysis": ["原因1", "原因2", "原因3"],
  "suggestions": ["建议1", "建议2", "建议3"]
}}

要求：
1) 各返回 3 条；
2) 语句简洁、可执行；
3) 中文输出；
4) 禁止输出额外说明文字。
""".strip()

        raw = call_llm(
            prompt,
            system="你是增长诊断顾问，必须输出严格 JSON。",
        )
        data = parse_llm_json(raw)
        if data is None:
            return None

        analysis_raw = data.get("analysis", [])
        suggestions_raw = data.get("suggestions", [])
        if not isinstance(analysis_raw, list) or not isinstance(suggestions_raw, list):
            return None

        analysis = [str(item).strip() for item in analysis_raw if str(item).strip()]
        suggestions = [
            str(item).strip() for item in suggestions_raw if str(item).strip()
        ]
        if len(analysis) < 3 or len(suggestions) < 3:
            return None

        return {"analysis": analysis[:3], "suggestions": suggestions[:3]}


def analyze_content_performance(
    views: int,
    likes: int,
    comments: int,
) -> dict[str, list[str]]:
    """便捷函数：直接返回复盘结果。"""
    agent = AnalysisAgent()
    return agent.analyze(views=views, likes=likes, comments=comments)

