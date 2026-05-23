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
from datetime import datetime, timedelta
from typing import List, Optional

import pytz
from sqlalchemy.orm import Session

from src.config import get_settings
from src.integrations.slack_client import SlackClient
from src.models.database import ActionItem, ReminderStatus
from src.repositories.action_item_repo import ActionItemRepository
from src.repositories.support_repos import ReminderRepository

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
        target_user = settings.daily_summary_target_user_id
        if not target_user:
            logger.warning("No DAILY_SUMMARY_TARGET_USER_ID configured — skipping reminders")
            return 0

        # Check daily cap
        today_count = self._reminder_repo.count_sent_today_for_user(target_user)
        daily_cap = 10  # sensible default
        if today_count >= daily_cap:
            logger.info("Daily reminder cap reached for %s (%d)", target_user, today_count)
            return 0

        # Collect all pending action items that need a reminder
        pending: List[ActionItem] = self._action_repo.get_all_pending()
        to_remind: List[ActionItem] = []

        for item in pending:
            if item.reminder_count >= _MAX_REMINDERS_PER_ITEM:
                continue
            sla_minutes = sla_minutes_map.get(item.sla_tier, settings.sla_normal_minutes)
            backoff_idx = min(item.reminder_count, len(_BACKOFF_MULTIPLIERS) - 1)
            effective_sla = sla_minutes * _BACKOFF_MULTIPLIERS[backoff_idx]

            item_age = (datetime.utcnow() - item.created_at).total_seconds() / 60
            if item.last_reminded_at:
                time_since_last = (datetime.utcnow() - item.last_reminded_at).total_seconds() / 60
                if time_since_last < effective_sla:
                    continue
            elif item_age < sla_minutes:
                continue

            to_remind.append(item)

        if not to_remind:
            return 0

        # Group and send
        reminder_text = self._build_reminder_text(to_remind)
        if reminder_text:
            success = self._slack.send_dm(target_user, reminder_text)
            if success:
                for item in to_remind:
                    self._action_repo.record_reminder_sent(item.id)
                    self._reminder_repo.create(
                        target_user_id=target_user,
                        action_item_id=item.id,
                        slack_channel_id=item.slack_channel_id,
                        slack_ts=item.slack_ts,
                        reminder_text=reminder_text,
                        scheduled_at=datetime.utcnow(),
                        sent_at=datetime.utcnow(),
                        status=ReminderStatus.sent,
                    )
                sent = len(to_remind)
                logger.info("Sent grouped reminder for %d items to %s", sent, target_user)

        return sent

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
        try:
            tz = pytz.timezone(settings.user_timezone)
        except pytz.UnknownTimeZoneError:
            tz = pytz.UTC
        now_local = datetime.now(tz)
        return settings.work_hours_start <= now_local.hour < settings.work_hours_end
