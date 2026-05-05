"""请求级语义契约绑定（ContextVar）：不扩展 router 形参，在线程内与 route_query 配对使用。"""
# NEW: bind_semantic_contract / get_semantic_contract — API 注入语义等价物
# NEW: expected_score_scope — exploration 阶段禁止 memory.service 持久化（与 evaluation.score_scope 编排一致）

from __future__ import annotations

from contextvars import ContextVar, Token
from typing import Optional

from .semantic_contract import ExecutionContract

_semantic_contract_var: ContextVar[Optional[ExecutionContract]] = ContextVar(
    "workflow_semantic_contract",
    default=None,
)

_expected_score_scope_var: ContextVar[Optional[str]] = ContextVar(
    "workflow_expected_score_scope",
    default=None,
)


def bind_semantic_contract(contract: Optional[ExecutionContract]) -> Token:
    """返回 Token，须在 finally 中 reset_semantic_contract(token)。"""
    return _semantic_contract_var.set(contract)


def reset_semantic_contract(token: Token) -> None:
    _semantic_contract_var.reset(token)


def get_semantic_contract() -> Optional[ExecutionContract]:
    return _semantic_contract_var.get()


def bind_expected_score_scope(scope: Optional[str]) -> Token:
    """绑定本轮预期 score_scope（plan → executor 区间）；finally 中 reset_expected_score_scope(token)。"""
    return _expected_score_scope_var.set(scope)


def reset_expected_score_scope(token: Token) -> None:
    _expected_score_scope_var.reset(token)


def get_expected_score_scope() -> Optional[str]:
    """为 exploration 时 memory.service 应跳过持久化；None 表示未绑定（保持原有写入行为）。"""
    return _expected_score_scope_var.get()
