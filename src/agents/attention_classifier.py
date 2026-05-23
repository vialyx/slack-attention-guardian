"""
Attention Classifier Agent.

Drives the multi-tier classification pipeline and persists results.
Also creates ActionItem records for messages that require attention.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from src.config import get_settings
from src.core.classifier import AttentionClassifier
from src.core.scoring import sla_tier_for_score
from src.models.database import MessageCategory
from src.models.schemas import ClassificationResult, SlackMessageEvent
from src.repositories.action_item_repo import ActionItemRepository
from src.repositories.message_repo import MessageRepository
from src.repositories.support_repos import AICostMetricRepository

logger = logging.getLogger(__name__)

# Categories that should generate an ActionItem
_ACTION_CATEGORIES = {
    MessageCategory.action_required,
    MessageCategory.blocker,
    MessageCategory.escalation,
    MessageCategory.jira_candidate,
    MessageCategory.awaiting_response,
}


class AttentionClassifierAgent:
    """
    Classifies messages and creates action items for anything requiring attention.
    """

    def __init__(self, db: Session, llm_client=None) -> None:
        self._db = db
        self._settings = get_settings()
        self._msg_repo = MessageRepository(db)
        self._action_repo = ActionItemRepository(db)
        self._cost_repo = AICostMetricRepository(db)
        self._classifier = AttentionClassifier(
            llm_client=llm_client, cost_repo=self._cost_repo
        )

    def process(self, event: SlackMessageEvent, message_id: int) -> ClassificationResult:
        """
        Classify a Slack message event and persist the result.
        Returns the ClassificationResult.
        """
        settings = self._settings
        result = self._classifier.classify(
            event,
            age_minutes=0.0,
            sla_minutes=settings.sla_normal_minutes,
        )

        logger.info(
            "Classified ts=%s category=%s score=%.1f tier=%s",
            event.ts,
            result.category.value,
            result.attention_score,
            result.processing_tier.value,
        )

        # Update the raw message record with classification results
        self._msg_repo.update_category(
            slack_ts=event.ts,
            category=result.category,
            attention_score=result.attention_score,
            urgency_score=result.urgency_score,
            ownership_score=result.ownership_score,
        )

        # Create an action item if the message warrants attention
        if result.category in _ACTION_CATEGORIES and result.attention_score >= 3.0:
            self._create_action_item(event, message_id, result)

        return result

    def _create_action_item(
        self,
        event: SlackMessageEvent,
        message_id: int,
        result: ClassificationResult,
    ) -> None:
        sla_tier = sla_tier_for_score(result.attention_score)
        sla_minutes_map = {
            "urgent": self._settings.sla_urgent_minutes,
            "normal": self._settings.sla_normal_minutes,
            "low": self._settings.sla_low_minutes,
            "minimal": self._settings.sla_next_morning_minutes,
        }
        sla_minutes = sla_minutes_map.get(sla_tier, self._settings.sla_normal_minutes)

        # Parse optional due date hint
        due_date: Optional[datetime] = None
        if result.due_date_hint:
            due_date = _parse_due_date_hint(result.due_date_hint)

        description = (
            f"[{result.category.value}] {event.text[:300]}"
            if len(event.text) > 300
            else f"[{result.category.value}] {event.text}"
        )

        self._action_repo.create(
            message_id=message_id,
            slack_ts=event.ts,
            slack_channel_id=event.channel,
            description=description,
            assigned_to_user_id=event.user or None,
            due_date=due_date,
            sla_tier=sla_tier,
        )
        logger.debug("ActionItem created for ts=%s sla=%s", event.ts, sla_tier)


def _parse_due_date_hint(hint: str) -> Optional[datetime]:
    """Best-effort parsing of a natural-language due date hint from LLM."""
    import re

    now = datetime.utcnow()
    h = hint.lower().strip()

    if "eod" in h or "end of day" in h:
        return now.replace(hour=18, minute=0, second=0, microsecond=0)
    if "tomorrow" in h:
        return (now + timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
    if "next week" in h:
        return (now + timedelta(weeks=1)).replace(hour=9, minute=0, second=0, microsecond=0)

    # Try ISO date format
    iso_match = re.search(r"\d{4}-\d{2}-\d{2}", hint)
    if iso_match:
        try:
            return datetime.strptime(iso_match.group(), "%Y-%m-%d")
        except ValueError:
            pass

    return None
