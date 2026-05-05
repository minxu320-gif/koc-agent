"""users 表模型。"""

from __future__ import annotations

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampedIDMixin


class User(TimestampedIDMixin, Base):
    __tablename__ = "users"

    nickname: Mapped[str] = mapped_column(String(100), nullable=False)
    profile: Mapped[str] = mapped_column(String(1000), nullable=False)

    topics: Mapped[list["Topic"]] = relationship(
        "Topic",
        back_populates="user",
        cascade="all, delete-orphan",
    )

