"""
Jira Action Agent.

Detects Jira-worthy messages and either:
- auto-creates Jira tickets (when jira_mode=auto)
- asks for user approval first (when jira_mode=approval)

Integrates with the LLM client to draft rich ticket descriptions.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from sqlalchemy.orm import Session

from src.config import get_settings
from src.integrations.jira_client import JiraClient
from src.integrations.slack_client import SlackClient
from src.models.database import JiraTicketStatus, MessageCategory
from src.models.schemas import ClassificationResult, SlackMessageEvent
from src.repositories.support_repos import JiraTicketRepository

logger = logging.getLogger(__name__)


class JiraActionAgent:
    """
    Evaluates messages classified as jira_candidate and creates / suggests tickets.
    """

    def __init__(
        self,
        db: Session,
        jira_client: Optional[JiraClient] = None,
        slack_client: Optional[SlackClient] = None,
        llm_client=None,
    ) -> None:
        self._db = db
        self._settings = get_settings()
        self._jira = jira_client or JiraClient()
        self._slack = slack_client or SlackClient()
        self._llm = llm_client
        self._ticket_repo = JiraTicketRepository(db)

    def evaluate(
        self,
        event: SlackMessageEvent,
        result: ClassificationResult,
    ) -> Optional[str]:
        """
        Evaluate a classified message for Jira ticket creation.
        Returns Jira issue key if created, else None.
        """
        if not result.jira_candidate:
            return None
        if result.category not in {
            MessageCategory.jira_candidate,
            MessageCategory.blocker,
            MessageCategory.escalation,
        }:
            return None

        # Check for existing ticket from this thread
        existing = self._ticket_repo.get_by_slack_ts(event.ts)
        if existing:
            logger.debug("Jira ticket already exists for ts=%s", event.ts)
            return existing.jira_issue_key

        # Draft ticket using LLM or fallback
        draft = self._draft_ticket(event, result)

        # Check for duplicates in Jira
        duplicates = self._jira.search_duplicates(draft["title"], limit=3) if self._settings.jira_base_url else []
        if duplicates:
            logger.info(
                "Potential duplicate Jira issues found for '%s': %s",
                draft["title"],
                [d.get("key") for d in duplicates],
            )

        # Store draft
        labels_str = ",".join(draft.get("labels", []))
        ticket_record = self._ticket_repo.create(
            slack_ts=event.ts,
            slack_channel_id=event.channel,
            title=draft["title"],
            description=draft["description"],
            priority=draft.get("priority", "Medium"),
            owner_user_id=event.user,
            labels=labels_str,
            status=JiraTicketStatus.pending_approval,
        )

        mode = self._settings.jira_mode
        if mode == "auto" and self._settings.jira_base_url:
            return self._auto_create(ticket_record.id, draft)
        else:
            self._request_approval(event, draft, ticket_record.id, duplicates)
            return None

    def _draft_ticket(self, event: SlackMessageEvent, result: ClassificationResult) -> dict:
        """Draft ticket fields using LLM if available, else simple fallback."""
        if self._llm and self._settings.openai_api_key:
            try:
                draft = self._llm.draft_jira_ticket(event.text)
                if draft and draft.get("title"):
                    return draft
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM ticket draft failed: %s", exc)

        # Fallback: derive from message
        title = event.text[:80].split("\n")[0].strip() or "Slack action item"
        return {
            "title": title,
            "description": f"Detected from Slack message:\n\n{event.text[:500]}",
            "priority": "Medium",
            "labels": [result.category.value],
        }

    def _auto_create(self, ticket_db_id: int, draft: dict) -> Optional[str]:
        """Auto-create the Jira issue without approval."""
        issue_key = self._jira.create_issue(
            title=draft["title"],
            description=draft["description"],
            priority=draft.get("priority", "Medium"),
            labels=draft.get("labels", []),
        )
        if issue_key:
            self._ticket_repo.update_status(
                ticket_db_id, JiraTicketStatus.created, jira_issue_key=issue_key
            )
            logger.info("Auto-created Jira ticket: %s", issue_key)
        return issue_key

    def _request_approval(
        self,
        event: SlackMessageEvent,
        draft: dict,
        ticket_db_id: int,
        duplicates: list,
    ) -> None:
        """Notify the user that a Jira ticket is ready for approval."""
        target_user = self._settings.daily_summary_target_user_id
        if not target_user:
            return

        dup_info = ""
        if duplicates:
            dup_keys = ", ".join(d.get("key", "?") for d in duplicates[:2])
            dup_info = f"\n⚠️ Possible duplicate(s): {dup_keys}"

        message = (
            f"🎯 *Jira Ticket Suggestion* (ID #{ticket_db_id}){dup_info}\n\n"
            f"*Title:* {draft['title']}\n"
            f"*Priority:* {draft.get('priority', 'Medium')}\n"
            f"*Description:* {draft['description'][:300]}\n\n"
            "Choose an action below to create or dismiss this ticket."
        )
        self._slack.send_dm(
            target_user,
            message,
            blocks=self._build_approval_blocks(ticket_db_id, message),
        )
        logger.info("Approval request sent for ticket #%d", ticket_db_id)

    def _build_approval_blocks(self, ticket_db_id: int, fallback_text: str) -> list[dict[str, Any]]:
        """Build Slack Block Kit controls for Jira approval and dismissal."""
        return [
            {
                "type": "section",
                "text": {
                    "type": "mrkdwn",
                    "text": fallback_text,
                },
            },
            {
                "type": "actions",
                "elements": [
                    {
                        "type": "button",
                        "action_id": f"jira_approve_{ticket_db_id}",
                        "style": "primary",
                        "text": {
                            "type": "plain_text",
                            "text": "Create ticket",
                        },
                        "value": str(ticket_db_id),
                    },
                    {
                        "type": "button",
                        "action_id": f"jira_reject_{ticket_db_id}",
                        "style": "danger",
                        "text": {
                            "type": "plain_text",
                            "text": "Dismiss",
                        },
                        "value": str(ticket_db_id),
                        "confirm": {
                            "title": {
                                "type": "plain_text",
                                "text": "Dismiss suggestion?",
                            },
                            "text": {
                                "type": "mrkdwn",
                                "text": "This will mark the Jira suggestion as rejected.",
                            },
                            "confirm": {
                                "type": "plain_text",
                                "text": "Dismiss",
                            },
                            "deny": {
                                "type": "plain_text",
                                "text": "Cancel",
                            },
                        },
                    },
                ],
            },
        ]

    def approve_ticket(self, ticket_db_id: int) -> Optional[str]:
        """Approve and create a pending Jira ticket."""
        ticket = self._ticket_repo.get_by_id(ticket_db_id)
        if not ticket or ticket.status != JiraTicketStatus.pending_approval:
            return None

        labels = [l for l in (ticket.labels or "").split(",") if l]
        issue_key = self._jira.create_issue(
            title=ticket.title,
            description=ticket.description,
            priority=ticket.priority,
            labels=labels,
        )
        if issue_key:
            self._ticket_repo.update_status(
                ticket_db_id, JiraTicketStatus.created, jira_issue_key=issue_key
            )
            logger.info("Approved and created Jira ticket: %s", issue_key)
        return issue_key

    def reject_ticket(self, ticket_db_id: int) -> bool:
        """Dismiss a pending Jira ticket suggestion."""
        ticket = self._ticket_repo.get_by_id(ticket_db_id)
        if not ticket or ticket.status != JiraTicketStatus.pending_approval:
            return False

        self._ticket_repo.update_status(ticket_db_id, JiraTicketStatus.rejected)
        logger.info("Rejected Jira ticket suggestion #%d", ticket_db_id)
        return True
