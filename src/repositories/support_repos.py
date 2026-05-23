"""Repositories for reminders, Jira tickets, and AI cost metrics."""

from __future__ import annotations

from datetime import datetime, date
from typing import List, Optional

from sqlalchemy.orm import Session

from src.models.database import (
    AICostMetric,
    JiraTicket,
    JiraTicketStatus,
    ProcessingTier,
    Reminder,
    ReminderStatus,
)


# ── Reminder ──────────────────────────────────────────────────────────────────


class ReminderRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def create(self, **kwargs) -> Reminder:
        reminder = Reminder(**kwargs)
        self._db.add(reminder)
        self._db.commit()
        self._db.refresh(reminder)
        return reminder

    def get_pending_due(self, as_of: Optional[datetime] = None) -> List[Reminder]:
        if as_of is None:
            as_of = datetime.utcnow()
        return (
            self._db.query(Reminder)
            .filter(
                Reminder.status == ReminderStatus.pending,
                Reminder.scheduled_at <= as_of,
            )
            .order_by(Reminder.scheduled_at.asc())
            .all()
        )

    def mark_sent(self, reminder_id: int) -> Optional[Reminder]:
        r = self._db.query(Reminder).filter(Reminder.id == reminder_id).first()
        if r:
            r.status = ReminderStatus.sent
            r.sent_at = datetime.utcnow()
            self._db.commit()
            self._db.refresh(r)
        return r

    def count_sent_today_for_user(self, user_id: str) -> int:
        today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
        return (
            self._db.query(Reminder)
            .filter(
                Reminder.target_user_id == user_id,
                Reminder.status == ReminderStatus.sent,
                Reminder.sent_at >= today_start,
            )
            .count()
        )


# ── Jira ticket ───────────────────────────────────────────────────────────────


class JiraTicketRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def create(self, **kwargs) -> JiraTicket:
        ticket = JiraTicket(**kwargs)
        self._db.add(ticket)
        self._db.commit()
        self._db.refresh(ticket)
        return ticket

    def get_by_id(self, ticket_id: int) -> Optional[JiraTicket]:
        return self._db.query(JiraTicket).filter(JiraTicket.id == ticket_id).first()

    def get_by_slack_ts(self, slack_ts: str) -> Optional[JiraTicket]:
        return self._db.query(JiraTicket).filter(JiraTicket.slack_ts == slack_ts).first()

    def get_pending_approval(self) -> List[JiraTicket]:
        return (
            self._db.query(JiraTicket)
            .filter(JiraTicket.status == JiraTicketStatus.pending_approval)
            .all()
        )

    def update_status(
        self,
        ticket_id: int,
        status: JiraTicketStatus,
        jira_issue_key: Optional[str] = None,
    ) -> Optional[JiraTicket]:
        ticket = self.get_by_id(ticket_id)
        if ticket:
            ticket.status = status
            if jira_issue_key:
                ticket.jira_issue_key = jira_issue_key
            ticket.updated_at = datetime.utcnow()
            self._db.commit()
            self._db.refresh(ticket)
        return ticket


# ── AI cost metrics ────────────────────────────────────────────────────────────


class AICostMetricRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def _get_or_create(self, today: str, tier: ProcessingTier, model: Optional[str]) -> AICostMetric:
        row = (
            self._db.query(AICostMetric)
            .filter(
                AICostMetric.date == today,
                AICostMetric.tier == tier,
            )
            .first()
        )
        if not row:
            row = AICostMetric(date=today, tier=tier, model=model)
            self._db.add(row)
            self._db.commit()
            self._db.refresh(row)
        return row

    def record_call(
        self,
        tier: ProcessingTier,
        model: Optional[str],
        prompt_tokens: int,
        completion_tokens: int,
        estimated_cost_usd: float,
    ) -> None:
        today = date.today().isoformat()
        row = self._get_or_create(today, tier, model)
        row.call_count += 1
        row.prompt_tokens += prompt_tokens
        row.completion_tokens += completion_tokens
        row.estimated_cost_usd += estimated_cost_usd
        row.updated_at = datetime.utcnow()
        self._db.commit()

    def record_avoided_call(self, tier: ProcessingTier) -> None:
        today = date.today().isoformat()
        row = self._get_or_create(today, tier, None)
        row.calls_avoided += 1
        row.updated_at = datetime.utcnow()
        self._db.commit()

    def get_today_summary(self) -> List[AICostMetric]:
        today = date.today().isoformat()
        return self._db.query(AICostMetric).filter(AICostMetric.date == today).all()

    def get_total_cost_usd(self) -> float:
        rows = self._db.query(AICostMetric).all()
        return sum(r.estimated_cost_usd for r in rows)
