"""Scoring / ranking: turn signals into ranked topic candidates."""

from __future__ import annotations

from typing import Any

from trending.schema import TrendSignal, TrendTopic

# 与 score_topic 内「+60」「上限 100」对齐，便于单测与后续接 evaluator 时在调用侧组合、再 clamp。
TOPIC_SCORE_BASELINE = 60
TOPIC_SCORE_MAX = 100


def score_topic(topic: dict[str, Any]) -> int:
    """爆款概率式规则分（0-100）。简单 if 规则，可直接改分支或在外层叠加 evaluator 输出。"""
    score = 0
    title = str(topic.get("title", ""))
    tags_raw = topic.get("tags", [])
    tags = tags_raw if isinstance(tags_raw, list) else []

    if "AI" in title:
        score += 20
    if len(tags) >= 2:
        score += 10
    if "赚钱" in title:
        score += 25

    return min(score + TOPIC_SCORE_BASELINE, TOPIC_SCORE_MAX)


class TopicRanker:
    """Map and rank ``TrendSignal`` rows into ``TrendTopic`` candidates."""

    def rank(self, signals: list[TrendSignal]) -> list[TrendTopic]:
        """Produce ranked topics from signals; default is a no-op list."""
        return []
