"""Multi-agent communication layer: in-process message bus."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from threading import Lock
from typing import Any, Callable
from uuid import uuid4

from observability.system_observability import log_agent_message

MessageHandler = Callable[[dict[str, Any]], None]


@dataclass
class AgentMessage:
    sender: str
    receiver: str
    message_type: str  # insight | request | result
    payload: dict[str, Any] = field(default_factory=dict)
    context_id: str = ""
    created_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
    message_id: str = field(default_factory=lambda: f"msg_{uuid4().hex[:12]}")

    def to_dict(self) -> dict[str, Any]:
        return {
            "from": self.sender,
            "to": self.receiver,
            "message_type": self.message_type,
            "payload": self.payload,
            "context_id": self.context_id,
            "created_at": self.created_at,
            "message_id": self.message_id,
        }


class MessageBus:
    """Thread-safe in-memory message bus for agent collaboration."""

    def __init__(self) -> None:
        self._messages: list[AgentMessage] = []
        self._subscribers: dict[str, list[tuple[str, MessageHandler]]] = defaultdict(list)
        self._lock = Lock()

    def publish(
        self,
        sender: str,
        receiver: str,
        message_type: str,
        payload: dict[str, Any] | None = None,
        context_id: str = "",
    ) -> dict[str, Any]:
        message = AgentMessage(
            sender=sender.strip(),
            receiver=receiver.strip(),
            message_type=message_type.strip(),
            payload=payload or {},
            context_id=context_id.strip(),
        )
        with self._lock:
            self._messages.append(message)
            handlers = list(self._subscribers.get(message.receiver, []))
        for subscribed_context, handler in handlers:
            if subscribed_context and subscribed_context != message.context_id:
                continue
            try:
                handler(message.to_dict())
            except Exception:
                # keep bus resilient; handler errors should not break publish
                continue
        msg_dict = message.to_dict()
        log_agent_message(msg_dict)
        return msg_dict

    def send_message(
        self,
        from_agent: str,
        to_agent: str,
        message: dict[str, Any],
        message_type: str = "insight",
        context_id: str = "",
    ) -> dict[str, Any]:
        return self.publish(
            sender=from_agent,
            receiver=to_agent,
            message_type=message_type,
            payload=message,
            context_id=context_id,
        )

    def subscribe(self, agent_name: str, handler: MessageHandler, context_id: str = "") -> None:
        name = agent_name.strip()
        context = context_id.strip()
        with self._lock:
            self._subscribers[name].append((context, handler))

    def unsubscribe(self, agent_name: str, handler: MessageHandler, context_id: str = "") -> None:
        name = agent_name.strip()
        context = context_id.strip()
        with self._lock:
            handlers = self._subscribers.get(name, [])
            target = (context, handler)
            if target in handlers:
                handlers.remove(target)

    def get_messages(
        self,
        context_id: str = "",
        receiver: str = "",
        sender: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        ctx = context_id.strip()
        rcv = receiver.strip()
        snd = sender.strip()
        with self._lock:
            matched = []
            for item in self._messages:
                if ctx and item.context_id != ctx:
                    continue
                if rcv and item.receiver != rcv:
                    continue
                if snd and item.sender != snd:
                    continue
                matched.append(item.to_dict())
        return matched[-max(1, limit) :]

    def clear_context(self, context_id: str) -> int:
        ctx = context_id.strip()
        if not ctx:
            return 0
        with self._lock:
            before = len(self._messages)
            self._messages = [m for m in self._messages if m.context_id != ctx]
            return before - len(self._messages)

    def on_message(self, context_id: str, agent_name: str = "", limit: int = 100) -> list[dict[str, Any]]:
        return self.get_messages(context_id=context_id, receiver=agent_name, limit=limit)

    def broadcast_message(
        self,
        from_agent: str,
        to_agents: list[str],
        message: dict[str, Any],
        message_type: str = "request",
        context_id: str = "",
    ) -> list[dict[str, Any]]:
        published: list[dict[str, Any]] = []
        for target in to_agents:
            published.append(
                self.send_message(
                    from_agent=from_agent,
                    to_agent=target,
                    message=message,
                    message_type=message_type,
                    context_id=context_id,
                )
            )
        return published


_GLOBAL_BUS = MessageBus()


def get_message_bus() -> MessageBus:
    return _GLOBAL_BUS

