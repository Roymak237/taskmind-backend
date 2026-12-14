from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

from sqlalchemy import DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TeachingSession(Base):
    __tablename__ = "teaching_sessions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid4()))
    platform: Mapped[str] = mapped_column(String(20), nullable=False)
    target_context: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="recording")
    consent_record: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    events: Mapped[list["RecordedEvent"]] = relationship(back_populates="session", cascade="all, delete-orphan", order_by="RecordedEvent.sequence")


class RecordedEvent(Base):
    __tablename__ = "recorded_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    session_id: Mapped[str] = mapped_column(ForeignKey("teaching_sessions.id", ondelete="CASCADE"), index=True)
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    event_type: Mapped[str] = mapped_column(String(30), nullable=False)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    application_context: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    target: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    input_data: Mapped[dict[str, Any]] = mapped_column("input", JSON, nullable=False, default=dict)
    screenshot_ref: Mapped[str | None] = mapped_column(String(500), nullable=True)
    capture_capabilities: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    session: Mapped[TeachingSession] = relationship(back_populates="events")
