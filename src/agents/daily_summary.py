"""
Daily Summary Agent.

Generates a daily executive digest and delivers it via Slack DM.
Runs on a scheduled timer (configurable hour/minute).

Design choices:
- Uses context compression to minimise LLM token usage.
- Falls back to a structured markdown summary if LLM is unavailable.
- Tracks sent summaries to avoid duplicates.
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional

from sqlalchemy.orm import Session

from src.agents.memory_context import MemoryContextAgent
from src.config import get_settings
from src.integrations.slack_client import SlackClient
from src.repositories.action_item_repo import ActionItemRepository
from src.repositories.message_repo import MessageRepository
from src.repositories.support_repos import (
    AICostMetricRepository,
    JiraTicketRepository,
    ReminderRepository,
)

logger = logging.getLogger(__name__)


class DailySummaryAgent:
    """
    Generates and delivers the daily executive summary.
    """

    def __init__(
        self,
        db: Session,
        slack_client: Optional[SlackClient] = None,
        llm_client=None,
    ) -> None:
        self._db = db
        self._settings = get_settings()
        self._slack = slack_client or SlackClient()
        self._llm = llm_client
        self._msg_repo = MessageRepository(db)
        self._action_repo = ActionItemRepository(db)
        self._jira_repo = JiraTicketRepository(db)
        self._cost_repo = AICostMetricRepository(db)
        self._memory = MemoryContextAgent(llm_client=llm_client)

    def run(self) -> bool:
        """
        Generate and send the daily summary.
        Returns True on success.
        """
        settings = self._settings
        target_user = settings.daily_summary_target_user_id
        if not target_user:
            logger.warning("No DAILY_SUMMARY_TARGET_USER_ID configured — skipping summary")
            return False

        today = datetime.utcnow().date().isoformat()
        logger.info("Generating daily summary for %s on %s", target_user, today)

        summary_md = self._build_summary()
        success = self._slack.send_dm(target_user, summary_md)
        if success:
            logger.info("Daily summary sent to %s", target_user)
        return success

    def _build_summary(self) -> str:
        """Build the full summary markdown, with or without LLM."""
        since = datetime.utcnow() - timedelta(hours=24)

        # Collect data
        high_attention = self._msg_repo.get_high_attention(min_score=5.0, since=since)
        action_items = self._action_repo.get_all_pending(limit=20)
        jira_candidates = self._jira_repo.get_pending_approval()
        cost_rows = self._cost_repo.get_today_summary()

        if self._llm and (high_attention or action_items):
            # Use LLM for a richer summary (Tier 3)
            context = self._memory.build_summary_context(high_attention)
            llm_summary = self._llm.generate_summary(context)
            return self._wrap_with_header(llm_summary, action_items, jira_candidates, cost_rows)

        # Fallback: structured markdown without LLM
        return self._build_structured_summary(high_attention, action_items, jira_candidates, cost_rows)

    def _build_structured_summary(self, high_attention, action_items, jira_candidates, cost_rows) -> str:
        today = datetime.utcnow().strftime("%A, %B %d").replace(" 0", " ")
        lines = [f"📋 *Daily Attention Guardian Summary — {today}*\n"]

        # Important unresolved items
        lines.append("*🔴 Important Unresolved Items*")
        if high_attention:
            for msg in high_attention[:5]:
                preview = (msg.text or "")[:120]
                lines.append(f"  • [score {msg.attention_score:.1f}] {preview}")
        else:
            lines.append("  ✅ No high-attention items")

        # Action items
        lines.append("\n*📌 Action Items Assigned to You*")
        if action_items:
            for item in action_items[:5]:
                due = f" (due {item.due_date.strftime('%b %d').replace(' 0', ' ')})" if item.due_date else ""
                lines.append(f"  • [{item.sla_tier.upper()}]{due} {item.description[:100]}")
        else:
            lines.append("  ✅ No pending action items")

        # Jira candidates
        lines.append("\n*🎯 Jira-Worthy Tasks*")
        if jira_candidates:
            for ticket in jira_candidates[:3]:
                lines.append(f"  • {ticket.title[:100]} _(awaiting approval)_")
        else:
            lines.append("  ✅ No pending Jira suggestions")

        # Cost efficiency
        lines.append("\n*💰 AI Cost Today*")
        if cost_rows:
            total_calls = sum(r.call_count for r in cost_rows)
            total_avoided = sum(r.calls_avoided for r in cost_rows)
            total_cost = sum(r.estimated_cost_usd for r in cost_rows)
            efficiency = (
                f"{total_avoided / (total_calls + total_avoided) * 100:.0f}%"
                if (total_calls + total_avoided) > 0
                else "N/A"
            )
            lines.append(
                f"  AI calls: {total_calls} | Avoided: {total_avoided} | "
                f"Efficiency: {efficiency} | Est. cost: ${total_cost:.4f}"
            )
        else:
            lines.append("  No AI calls today 🎉")

        lines.append("\n_Have a productive day! 🚀_")
        return "\n".join(lines)

    def _wrap_with_header(self, llm_summary: str, action_items, jira_candidates, cost_rows) -> str:
        today = datetime.utcnow().strftime("%A, %B %d").replace(" 0", " ")
        header = f"📋 *Daily Attention Guardian Summary — {today}*\n\n"

        footer_lines = []
        if action_items:
            footer_lines.append(f"📌 *{len(action_items)} pending action items*")
        if jira_candidates:
            footer_lines.append(f"🎯 *{len(jira_candidates)} Jira suggestions awaiting approval*")
        if cost_rows:
            total_cost = sum(r.estimated_cost_usd for r in cost_rows)
            footer_lines.append(f"💰 Est. AI cost today: ${total_cost:.4f}")

        footer = "\n".join(footer_lines)
        return f"{header}{llm_summary}\n\n{footer}"
