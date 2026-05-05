"""contents 表模型。"""

from __future__ import annotations

from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from models.base import Base, TimestampedIDMixin


class Content(TimestampedIDMixin, Base):
    __tablename__ = "contents"

    topic_id: Mapped[int] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    script: Mapped[str] = mapped_column(Text, nullable=False)
    tags: Mapped[str] = mapped_column(
        String(500),
        nullable=False,
        default="",
        server_default="",
        comment="逗号分隔标签",
    )

    topic: Mapped["Topic"] = relationship("Topic", back_populates="contents")
    analyses: Mapped[list["Analysis"]] = relationship(
        "Analysis",
        back_populates="content",
        cascade="all, delete-orphan",
    )

