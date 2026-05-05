"""Agent 基类占位，便于后续接入 LLM 与工具。"""


class AgentContext:
    """单次请求 / 会话上下文占位。"""

    def __init__(self, session_id: str | None = None):
        self.session_id = session_id


class BaseAgent:
    """扩展具体 Agent 时继承此类。"""

    async def run(self, message: str, ctx: AgentContext | None = None) -> str:
        raise NotImplementedError
