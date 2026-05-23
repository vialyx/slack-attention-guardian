"""Repository for action items."""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy.orm import Session

from src.models.database import ActionItem


class ActionItemRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def create(self, **kwargs) -> ActionItem:
        item = ActionItem(**kwargs)
        self._db.add(item)
        self._db.commit()
        self._db.refresh(item)
        return item

    def get_by_id(self, item_id: int) -> Optional[ActionItem]:
        return self._db.query(ActionItem).filter(ActionItem.id == item_id).first()

    def get_pending_for_user(self, user_id: str) -> List[ActionItem]:
        return (
            self._db.query(ActionItem)
            .filter(
                ActionItem.assigned_to_user_id == user_id,
                ActionItem.is_completed.is_(False),
            )
            .order_by(ActionItem.due_date.asc().nulls_last(), ActionItem.created_at.asc())
            .all()
        )

    def get_overdue(self, as_of: Optional[datetime] = None) -> List[ActionItem]:
        if as_of is None:
            as_of = datetime.utcnow()
        return (
            self._db.query(ActionItem)
            .filter(
                ActionItem.is_completed.is_(False),
                ActionItem.due_date.isnot(None),
                ActionItem.due_date < as_of,
            )
            .all()
        )

    def get_needing_reminder(
        self, sla_minutes: int, limit: int = 50
    ) -> List[ActionItem]:
        """Return items where no reminder was sent within the SLA window."""
        cutoff = datetime.utcnow()
        from datetime import timedelta

        sla_cutoff = datetime.utcnow() - timedelta(minutes=sla_minutes)
        return (
            self._db.query(ActionItem)
            .filter(
                ActionItem.is_completed.is_(False),
                (ActionItem.last_reminded_at.is_(None))
                | (ActionItem.last_reminded_at < sla_cutoff),
                ActionItem.created_at < cutoff,
            )
            .limit(limit)
            .all()
        )

    def mark_completed(self, item_id: int) -> Optional[ActionItem]:
        item = self.get_by_id(item_id)
        if item:
            item.is_completed = True
            item.completed_at = datetime.utcnow()
            self._db.commit()
            self._db.refresh(item)
        return item

    def record_reminder_sent(self, item_id: int) -> Optional[ActionItem]:
        item = self.get_by_id(item_id)
        if item:
            item.reminder_count += 1
            item.last_reminded_at = datetime.utcnow()
            self._db.commit()
            self._db.refresh(item)
        return item

    def get_all_pending(self, limit: int = 100) -> List[ActionItem]:
        return (
            self._db.query(ActionItem)
            .filter(ActionItem.is_completed.is_(False))
            .order_by(ActionItem.created_at.desc())
            .limit(limit)
            .all()
        )
