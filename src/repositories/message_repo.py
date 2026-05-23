"""
Repository for raw Slack messages.
Follows the Repository pattern — all DB access goes through this class.
"""

from __future__ import annotations

from datetime import datetime
from typing import List, Optional

from sqlalchemy.orm import Session

from src.models.database import Message, MessageCategory


class MessageRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def create(self, **kwargs) -> Message:
        msg = Message(**kwargs)
        self._db.add(msg)
        self._db.commit()
        self._db.refresh(msg)
        return msg

    def get_by_ts(self, slack_ts: str) -> Optional[Message]:
        return self._db.query(Message).filter(Message.slack_ts == slack_ts).first()

    def get_unresolved_by_channel(self, channel_id: str, limit: int = 50) -> List[Message]:
        return (
            self._db.query(Message)
            .filter(Message.slack_channel_id == channel_id, Message.is_resolved.is_(False))
            .order_by(Message.created_at.desc())
            .limit(limit)
            .all()
        )

    def get_unresolved_for_user(self, user_id: str, limit: int = 50) -> List[Message]:
        return (
            self._db.query(Message)
            .filter(Message.slack_user_id == user_id, Message.is_resolved.is_(False))
            .order_by(Message.attention_score.desc())
            .limit(limit)
            .all()
        )

    def get_high_attention(
        self,
        min_score: float = 6.0,
        since: Optional[datetime] = None,
        limit: int = 20,
    ) -> List[Message]:
        q = self._db.query(Message).filter(
            Message.attention_score >= min_score,
            Message.is_resolved.is_(False),
        )
        if since:
            q = q.filter(Message.created_at >= since)
        return q.order_by(Message.attention_score.desc()).limit(limit).all()

    def mark_resolved(self, slack_ts: str) -> Optional[Message]:
        msg = self.get_by_ts(slack_ts)
        if msg:
            msg.is_resolved = True
            msg.resolved_at = datetime.utcnow()
            self._db.commit()
            self._db.refresh(msg)
        return msg

    def update_category(
        self,
        slack_ts: str,
        category: MessageCategory,
        attention_score: float,
        urgency_score: float,
        ownership_score: float,
    ) -> Optional[Message]:
        msg = self.get_by_ts(slack_ts)
        if msg:
            msg.category = category
            msg.attention_score = attention_score
            msg.urgency_score = urgency_score
            msg.ownership_score = ownership_score
            self._db.commit()
            self._db.refresh(msg)
        return msg

    def count_by_category_since(self, since: datetime) -> dict:
        rows = (
            self._db.query(Message.category, Message)
            .filter(Message.created_at >= since)
            .all()
        )
        counts: dict = {}
        for row in rows:
            key = row[0].value if row[0] else "unclassified"
            counts[key] = counts.get(key, 0) + 1
        return counts
