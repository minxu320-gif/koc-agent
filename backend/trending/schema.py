"""Trending Radar domain models (signal → topic)."""


class TrendSignal:
    def __init__(self, keyword: str, source: str, heat: float):
        self.keyword = keyword
        self.source = source
        self.heat = heat


class TrendTopic:
    def __init__(self, title: str, score: float, tags: list, angle: str):
        self.title = title
        self.score = score
        self.tags = tags
        self.angle = angle
