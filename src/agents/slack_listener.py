"""
Slack Listener Agent.

Processes incoming Slack events (webhooks) and routes them through
the classification pipeline. This agent is the entry point for all
Slack message events.
"""

from __future__ import annotations

import json
import logging
from typing import Optional

from sqlalchemy.orm import Session

from src.agents.attention_classifier import AttentionClassifierAgent
from src.models.database import Message, MessageCategory, ProcessingTier
from src.models.schemas import SlackMessageEvent
from src.repositories.message_repo import MessageRepository

logger = logging.getLogger(__name__)

# Message types we care about
_SUPPORTED_SUBTYPES = {None, "bot_message", "thread_broadcast"}


class SlackListenerAgent:
    """
    Receives normalised Slack message events, deduplicates them,
    persists raw messages, and dispatches to the classifier agent.
    """

    def __init__(self, db: Session, classifier_agent: AttentionClassifierAgent) -> None:
        self._db = db
        self._repo = MessageRepository(db)
        self._classifier = classifier_agent

    def handle_message_event(self, payload: dict) -> Optional[Message]:
        """
        Process a Slack Events API message payload.
        Returns the persisted Message record, or None if skipped.
        """
        event = payload.get("event", payload)

        # Skip non-message events and edits/deletes
        if event.get("type") != "message":
            return None
        subtype = event.get("subtype")
        if subtype and subtype not in _SUPPORTED_SUBTYPES:
            logger.debug("Skipping subtype: %s", subtype)
            return None

        ts = event.get("ts")
        channel = event.get("channel")
        user = event.get("user") or event.get("bot_id", "")
        text = event.get("text", "")

        if not ts or not channel:
            logger.warning("Message event missing ts or channel")
            return None

        # Idempotency: skip already-processed messages
        if self._repo.get_by_ts(ts):
            logger.debug("Duplicate message ts=%s — skipping", ts)
            return None

        slack_event = SlackMessageEvent(
            ts=ts,
            channel=channel,
            user=user,
            text=text,
            thread_ts=event.get("thread_ts"),
            channel_type=event.get("channel_type"),
            raw_payload=json.dumps(event),
        )

        # Persist raw message first (before classification)
        msg = self._repo.create(
            slack_ts=ts,
            slack_channel_id=channel,
            slack_thread_ts=event.get("thread_ts"),
            slack_user_id=user,
            text=text,
            raw_payload=json.dumps(event),
            category=MessageCategory.unclassified,
        )

        # Dispatch to classifier
        try:
            self._classifier.process(slack_event, msg.id)
        except Exception as exc:  # noqa: BLE001
            logger.error("Classification failed for ts=%s: %s", ts, exc)

        return msg

    def handle_reaction_added(self, payload: dict) -> None:
        """
        When a reaction is added to a message, consider it 'acknowledged'
        and potentially mark the associated action item as resolved.
        """
        event = payload.get("event", payload)
        item = event.get("item", {})
        ts = item.get("ts")
        if ts:
            self._repo.mark_resolved(ts)
            logger.info("Message ts=%s marked resolved via reaction", ts)
