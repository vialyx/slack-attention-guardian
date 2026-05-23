"""Pydantic schemas used for API request/response validation and internal DTOs."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field

from src.models.database import (
    JiraTicketStatus,
    MessageCategory,
    ProcessingTier,
    ReminderStatus,
)


# ── Classification result ─────────────────────────────────────────────────────


class ClassificationResult(BaseModel):
    category: MessageCategory
    confidence: float = Field(ge=0.0, le=1.0)
    urgency_score: float = Field(ge=0.0, le=10.0)
    ownership_score: float = Field(ge=0.0, le=10.0)
    attention_score: float = Field(ge=0.0, le=10.0)
    processing_tier: ProcessingTier
    reasoning: Optional[str] = None
    detected_keywords: List[str] = Field(default_factory=list)
    due_date_hint: Optional[str] = None
    jira_candidate: bool = False


# ── Slack event input ─────────────────────────────────────────────────────────


class SlackMessageEvent(BaseModel):
    """Normalised representation of an incoming Slack message event."""

    ts: str
    channel: str
    user: str
    text: str
    thread_ts: Optional[str] = None
    channel_type: Optional[str] = None  # "channel" | "im" | "group"
    raw_payload: Optional[str] = None


# ── Action item ───────────────────────────────────────────────────────────────


class ActionItemCreate(BaseModel):
    message_id: int
    slack_ts: str
    slack_channel_id: str
    description: str
    assigned_to_user_id: Optional[str] = None
    due_date: Optional[datetime] = None
    sla_tier: str = "normal"


class ActionItemResponse(BaseModel):
    id: int
    slack_ts: str
    slack_channel_id: str
    description: str
    assigned_to_user_id: Optional[str]
    due_date: Optional[datetime]
    is_completed: bool
    reminder_count: int
    sla_tier: str
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Jira ──────────────────────────────────────────────────────────────────────


class JiraTicketDraft(BaseModel):
    slack_ts: str
    slack_channel_id: str
    title: str
    description: str
    priority: str = "Medium"
    owner_user_id: Optional[str] = None
    labels: List[str] = Field(default_factory=list)


class JiraTicketResponse(BaseModel):
    id: int
    slack_ts: str
    jira_issue_key: Optional[str]
    title: str
    status: JiraTicketStatus
    created_at: datetime

    model_config = {"from_attributes": True}


# ── Reminder ──────────────────────────────────────────────────────────────────


class ReminderResponse(BaseModel):
    id: int
    target_user_id: str
    reminder_text: str
    scheduled_at: datetime
    status: ReminderStatus

    model_config = {"from_attributes": True}


# ── Daily summary ─────────────────────────────────────────────────────────────


class DailySummaryResponse(BaseModel):
    id: int
    target_user_id: str
    summary_date: str
    content: str
    sent_at: Optional[datetime]

    model_config = {"from_attributes": True}


# ── Cost metrics ──────────────────────────────────────────────────────────────


class CostMetricResponse(BaseModel):
    date: str
    tier: ProcessingTier
    model: Optional[str]
    call_count: int
    prompt_tokens: int
    completion_tokens: int
    estimated_cost_usd: float
    calls_avoided: int

    model_config = {"from_attributes": True}


# ── Health ────────────────────────────────────────────────────────────────────


class HealthResponse(BaseModel):
    status: str
    version: str = "1.0.0"
    database: str
    scheduler: str
