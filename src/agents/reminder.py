"""
Reminder Agent.

Orchestrates intelligent reminders:
- Groups related items to reduce noise
- Respects work hours and timezones
- Applies exponential backoff to avoid spam
- Enforces per-user daily reminder caps
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import datetime, timedelta
from typing import List, Optional

from sqlalchemy.orm import Session

from src.config import get_settings
from src.integrations.slack_client import SlackClient
from src.models.database import ActionItem, ReminderStatus
from src.repositories.action_item_repo import ActionItemRepository
from src.repositories.support_repos import ReminderRepository
from src.utils.timezone import is_work_hours

logger = logging.getLogger(__name__)

# Maximum reminders per item before we stop nagging
_MAX_REMINDERS_PER_ITEM = 5

# Backoff multiplier per reminder: 1x, 2x, 4x, 8x, 16x SLA
_BACKOFF_MULTIPLIERS = [1, 2, 4, 8, 16]


class ReminderAgent:
    """
    Processes pending action items and sends reminders at the right time.
    Designed to run on a scheduled tick (e.g. every 5 minutes).
    """

    def __init__(self, db: Session, slack_client: Optional[SlackClient] = None) -> None:
        self._db = db
        self._settings = get_settings()
        self._action_repo = ActionItemRepository(db)
        self._reminder_repo = ReminderRepository(db)
        self._slack = slack_client or SlackClient()

    def tick(self) -> int:
        """
        Check for items needing reminders and send them.
        Returns number of reminders sent.
        """
        if not self._is_work_hours():
            logger.debug("Outside work hours — skipping reminder tick")
            return 0

        settings = self._settings
        sla_minutes_map = {
            "urgent": settings.sla_urgent_minutes,
            "normal": settings.sla_normal_minutes,
            "low": settings.sla_low_minutes,
            "minimal": settings.sla_next_morning_minutes,
        }

        sent = 0
        daily_cap = 10  # sensible default
        now_utc = datetime.utcnow()

        # Collect all pending action items that need a reminder
        pending: List[ActionItem] = self._action_repo.get_all_pending()
        to_remind: List[ActionItem] = []

        for item in pending:
            if item.reminder_count >= _MAX_REMINDERS_PER_ITEM:
                continue
            sla_minutes = sla_minutes_map.get(item.sla_tier, settings.sla_normal_minutes)
            backoff_idx = min(item.reminder_count, len(_BACKOFF_MULTIPLIERS) - 1)
            effective_sla = sla_minutes * _BACKOFF_MULTIPLIERS[backoff_idx]

            item_age = (now_utc - item.created_at).total_seconds() / 60
            if item.last_reminded_at:
                time_since_last = (now_utc - item.last_reminded_at).total_seconds() / 60
                if time_since_last < effective_sla:
                    continue
            elif item_age < sla_minutes:
                continue

            to_remind.append(item)

        if not to_remind:
            return 0

        # Group and send by target user
        grouped_items: dict[str, List[ActionItem]] = defaultdict(list)
        for item in to_remind:
            target_user = self._resolve_target_user_id(item)
            if not target_user:
                logger.warning("No reminder target configured for action item %s", item.id)
                continue
            grouped_items[target_user].append(item)

        for target_user, user_items in grouped_items.items():
            today_count = self._reminder_repo.count_sent_today_for_user(target_user)
            if today_count >= daily_cap:
                logger.info("Daily reminder cap reached for %s (%d)", target_user, today_count)
                continue

            available_slots = max(daily_cap - today_count, 0)
            if available_slots == 0:
                continue

            batch = user_items[:available_slots]
            reminder_text = self._build_reminder_text(batch)
            if not reminder_text:
                continue

            success = self._slack.send_dm(target_user, reminder_text)
            if success:
                for item in batch:
                    self._action_repo.record_reminder_sent(item.id)
                    self._reminder_repo.create(
                        target_user_id=target_user,
                        action_item_id=item.id,
                        slack_channel_id=item.slack_channel_id,
                        slack_ts=item.slack_ts,
                        reminder_text=reminder_text,
                        scheduled_at=now_utc,
                        sent_at=now_utc,
                        status=ReminderStatus.sent,
                    )
                sent += len(batch)
                logger.info("Sent grouped reminder for %d items to %s", len(batch), target_user)

        return sent

    def _resolve_target_user_id(self, item: ActionItem) -> Optional[str]:
        """Resolve who should receive a reminder for the given action item."""
        if item.assigned_to_user_id:
            return item.assigned_to_user_id
        return self._settings.daily_summary_target_user_id or None

    def _build_reminder_text(self, items: List[ActionItem]) -> str:
        """Build a grouped, readable reminder message."""
        if not items:
            return ""

        lines = ["🔔 *Attention Guardian Reminder*\n"]

        # Group by channel
        by_channel: dict = {}
        for item in items:
            ch = item.slack_channel_id
            by_channel.setdefault(ch, []).append(item)

        for channel, channel_items in by_channel.items():
            lines.append(f"*#{channel}*")
            for item in channel_items[:5]:
                preview = item.description[:120]
                sla_label = item.sla_tier.upper()
                lines.append(f"  • [{sla_label}] {preview}")
            if len(channel_items) > 5:
                lines.append(f"  … and {len(channel_items) - 5} more")

        lines.append("\n_Reply or react ✅ to dismiss._")
        return "\n".join(lines)

    def _is_work_hours(self) -> bool:
        """Check if current time is within configured work hours."""
        settings = self._settings
        return is_work_hours(
            settings.user_timezone,
            settings.work_hours_start,
            settings.work_hours_end,
        )
