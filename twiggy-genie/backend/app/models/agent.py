"""AgentSession and AgentMessage ORM models with explicit conversation state machine."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import Float, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UTCDateTime, utcnow

if TYPE_CHECKING:
    from app.models.user import User


class AgentSession(Base):
    __tablename__ = "agent_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(160), nullable=False, default="New Order Chat")
    state: Mapped[str] = mapped_column(String(40), nullable=False, default="DISCOVERY", index=True)
    pending_confirmation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    pending_cart_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    high_value_approved_for_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    session_allergens: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    session_budget: Mapped[float | None] = mapped_column(Float, nullable=True)
    last_order_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime(), default=utcnow, onupdate=utcnow, nullable=False
    )

    user: Mapped["User"] = relationship(back_populates="agent_sessions")
    messages: Mapped[list["AgentMessage"]] = relationship(
        back_populates="session",
        cascade="all, delete-orphan",
        order_by="AgentMessage.id",
    )


class AgentMessage(Base):
    __tablename__ = "agent_messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    session_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("agent_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(20), nullable=False)  # user | assistant
    content: Mapped[str] = mapped_column(Text, nullable=False)
    tool_traces: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    state_after: Mapped[str | None] = mapped_column(String(40), nullable=True)
    token_usage: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow, nullable=False)

    session: Mapped["AgentSession"] = relationship(back_populates="messages")
