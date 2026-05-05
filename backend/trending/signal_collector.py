"""Signal layer: gather trend signals from external or internal sources."""

from __future__ import annotations

from typing import TypedDict

from trending.schema import TrendSignal


class TrendSignalRow(TypedDict):
    """Wire format for one signal row (mock, API, or crawler)."""

    keyword: str
    source: str
    heat: float


def collect_trending_signals() -> list[TrendSignalRow]:
    """Return raw trend rows. Mock today; swap body for HTTP / crawler later."""
    return [
        {"keyword": "AI替代岗位", "source": "weibo", "heat": 0.95},
        {"keyword": "副业赚钱", "source": "xiaohongshu", "heat": 0.88},
        {"keyword": "留学生回国就业", "source": "zhihu", "heat": 0.82},
        {"keyword": "短视频带货", "source": "douyin", "heat": 0.91},
    ]


def signals_from_rows(rows: list[TrendSignalRow]) -> list[TrendSignal]:
    """Map wire rows to domain objects; reuse when real backends return the same shape."""
    return [
        TrendSignal(keyword=r["keyword"], source=r["source"], heat=float(r["heat"]))
        for r in rows
    ]


class SignalCollector:
    """Pluggable entry point for hot-topic / keyword signals."""

    def collect(self) -> list[TrendSignal]:
        rows = collect_trending_signals()
        return signals_from_rows(rows)
