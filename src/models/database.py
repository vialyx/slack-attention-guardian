"""
SQLAlchemy ORM models and database engine setup.
Supports SQLite (MVP) and PostgreSQL (production) via DATABASE_URL.
"""

from __future__ import annotations

import enum
from datetime import datetime
from pathlib import Path

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    Integer,
    String,
    Text,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from src.config import get_settings


# ── Enums ─────────────────────────────────────────────────────────────────────


class MessageCategory(str, enum.Enum):
    action_required = "action_required"
    awaiting_response = "awaiting_response"
    informational = "informational"
    blocker = "blocker"
    escalation = "escalation"
    meeting_followup = "meeting_followup"
    jira_candidate = "jira_candidate"
    low_priority = "low_priority"
    unclassified = "unclassified"


class ReminderStatus(str, enum.Enum):
    pending = "pending"
    sent = "sent"
    dismissed = "dismissed"
    snoozed = "snoozed"


class JiraTicketStatus(str, enum.Enum):
    suggested = "suggested"
    pending_approval = "pending_approval"
    created = "created"
    rejected = "rejected"


class ProcessingTier(str, enum.Enum):
    tier1 = "tier1"
    tier2 = "tier2"
    tier3 = "tier3"


# ── Base ──────────────────────────────────────────────────────────────────────


class Base(DeclarativeBase):
    pass


# ── Models ────────────────────────────────────────────────────────────────────


class Message(Base):
    """Raw Slack message captured by the listener agent."""

    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slack_ts = Column(String(32), unique=True, nullable=False, index=True)
    slack_channel_id = Column(String(32), nullable=False, index=True)
    slack_thread_ts = Column(String(32), nullable=True, index=True)
    slack_user_id = Column(String(32), nullable=False, index=True)
    text = Column(Text, nullable=False)
    category = Column(
        Enum(MessageCategory),
        nullable=False,
        default=MessageCategory.unclassified,
    )
    attention_score = Column(Float, nullable=False, default=0.0)
    urgency_score = Column(Float, nullable=False, default=0.0)
    ownership_score = Column(Float, nullable=False, default=0.0)
    processing_tier = Column(Enum(ProcessingTier), nullable=True)
    is_resolved = Column(Boolean, nullable=False, default=False)
    resolved_at = Column(DateTime, nullable=True)
    raw_payload = Column(Text, nullable=True)  # JSON blob
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class ActionItem(Base):
    """Action item extracted from a Slack message."""

    __tablename__ = "action_items"

    id = Column(Integer, primary_key=True, autoincrement=True)
    message_id = Column(Integer, nullable=False, index=True)
    slack_ts = Column(String(32), nullable=False, index=True)
    slack_channel_id = Column(String(32), nullable=False)
    assigned_to_user_id = Column(String(32), nullable=True)
    description = Column(Text, nullable=False)
    due_date = Column(DateTime, nullable=True)
    is_completed = Column(Boolean, nullable=False, default=False)
    completed_at = Column(DateTime, nullable=True)
    reminder_count = Column(Integer, nullable=False, default=0)
    last_reminded_at = Column(DateTime, nullable=True)
    sla_tier = Column(String(16), nullable=False, default="normal")
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class Reminder(Base):
    """Scheduled reminder for an action item or message."""

    __tablename__ = "reminders"

    id = Column(Integer, primary_key=True, autoincrement=True)
    target_user_id = Column(String(32), nullable=False, index=True)
    action_item_id = Column(Integer, nullable=True)
    message_id = Column(Integer, nullable=True)
    slack_channel_id = Column(String(32), nullable=True)
    slack_ts = Column(String(32), nullable=True)
    reminder_text = Column(Text, nullable=False)
    scheduled_at = Column(DateTime, nullable=False)
    sent_at = Column(DateTime, nullable=True)
    status = Column(
        Enum(ReminderStatus),
        nullable=False,
        default=ReminderStatus.pending,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class DailySummary(Base):
    """Daily executive summary generated for a user."""

    __tablename__ = "daily_summaries"

    id = Column(Integer, primary_key=True, autoincrement=True)
    target_user_id = Column(String(32), nullable=False, index=True)
    summary_date = Column(String(10), nullable=False)  # YYYY-MM-DD
    content = Column(Text, nullable=False)
    sent_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)


class JiraTicket(Base):
    """Jira ticket created or suggested from a Slack conversation."""

    __tablename__ = "jira_tickets"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slack_ts = Column(String(32), nullable=False, index=True)
    slack_channel_id = Column(String(32), nullable=False)
    jira_issue_key = Column(String(32), nullable=True)
    title = Column(Text, nullable=False)
    description = Column(Text, nullable=False)
    priority = Column(String(16), nullable=False, default="Medium")
    owner_user_id = Column(String(32), nullable=True)
    labels = Column(Text, nullable=True)  # comma-separated
    status = Column(
        Enum(JiraTicketStatus),
        nullable=False,
        default=JiraTicketStatus.suggested,
    )
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class UserPreference(Base):
    """Per-user preferences and learned behavior."""

    __tablename__ = "user_preferences"

    id = Column(Integer, primary_key=True, autoincrement=True)
    slack_user_id = Column(String(32), unique=True, nullable=False, index=True)
    timezone = Column(String(64), nullable=False, default="UTC")
    work_hours_start = Column(Integer, nullable=False, default=9)
    work_hours_end = Column(Integer, nullable=False, default=18)
    max_reminders_per_day = Column(Integer, nullable=False, default=5)
    receive_daily_summary = Column(Boolean, nullable=False, default=True)
    jira_auto_mode = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


class AICostMetric(Base):
    """Tracks AI/LLM cost and call volume for observability."""

    __tablename__ = "ai_cost_metrics"

    id = Column(Integer, primary_key=True, autoincrement=True)
    date = Column(String(10), nullable=False, index=True)  # YYYY-MM-DD
    tier = Column(Enum(ProcessingTier), nullable=False)
    model = Column(String(64), nullable=True)
    call_count = Column(Integer, nullable=False, default=0)
    prompt_tokens = Column(Integer, nullable=False, default=0)
    completion_tokens = Column(Integer, nullable=False, default=0)
    estimated_cost_usd = Column(Float, nullable=False, default=0.0)
    calls_avoided = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at = Column(DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow)


# ── Engine & Session ──────────────────────────────────────────────────────────


def _build_engine():
    settings = get_settings()
    url = settings.database_url
    connect_args = {}
    if url.startswith("sqlite"):
        connect_args = {"check_same_thread": False}
        db_path = url.replace("sqlite:///", "", 1)
        if db_path and db_path != ":memory:":
            Path(db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
    return create_engine(url, connect_args=connect_args, echo=(settings.app_env == "development"))


engine = _build_engine()
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


def init_db() -> None:
    """Create all tables (idempotent — safe to call on every startup)."""
    Base.metadata.create_all(bind=engine)


def get_db():
    """FastAPI dependency that yields a database session."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
