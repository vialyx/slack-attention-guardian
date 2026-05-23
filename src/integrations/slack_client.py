"""
Slack API client wrapper.

Wraps the official slack-sdk WebClient with convenience methods
used by the agents. All Slack I/O should flow through this class
to ensure a single place for error handling, logging, and retry logic.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from slack_sdk import WebClient
from slack_sdk.errors import SlackApiError

from src.config import get_settings

logger = logging.getLogger(__name__)


class SlackClient:
    def __init__(self, token: Optional[str] = None) -> None:
        settings = get_settings()
        self._client = WebClient(token=token or settings.slack_bot_token)

    # ── Messaging ─────────────────────────────────────────────────────────────

    def send_dm(self, user_id: str, text: str, blocks: Optional[List[Dict]] = None) -> bool:
        """Send a direct message to a user."""
        try:
            response = self._client.conversations_open(users=user_id)
            channel_id = response["channel"]["id"]
            kwargs: Dict[str, Any] = {"channel": channel_id, "text": text}
            if blocks:
                kwargs["blocks"] = blocks
            self._client.chat_postMessage(**kwargs)
            logger.info("DM sent to %s", user_id)
            return True
        except SlackApiError as e:
            logger.error("Failed to send DM to %s: %s", user_id, e.response["error"])
            return False

    def post_message(
        self,
        channel: str,
        text: str,
        thread_ts: Optional[str] = None,
        blocks: Optional[List[Dict]] = None,
    ) -> bool:
        """Post a message to a channel or thread."""
        try:
            kwargs: Dict[str, Any] = {"channel": channel, "text": text}
            if thread_ts:
                kwargs["thread_ts"] = thread_ts
            if blocks:
                kwargs["blocks"] = blocks
            self._client.chat_postMessage(**kwargs)
            return True
        except SlackApiError as e:
            logger.error("Failed to post to %s: %s", channel, e.response["error"])
            return False

    # ── Conversations ─────────────────────────────────────────────────────────

    def get_channel_history(
        self,
        channel_id: str,
        oldest: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict]:
        """Fetch recent messages from a channel."""
        try:
            kwargs: Dict[str, Any] = {"channel": channel_id, "limit": limit}
            if oldest:
                kwargs["oldest"] = oldest
            response = self._client.conversations_history(**kwargs)
            return response.get("messages", [])
        except SlackApiError as e:
            logger.error("Failed to fetch history for %s: %s", channel_id, e.response["error"])
            return []

    def get_thread_replies(self, channel_id: str, thread_ts: str) -> List[Dict]:
        """Fetch all replies in a thread."""
        try:
            response = self._client.conversations_replies(
                channel=channel_id, ts=thread_ts
            )
            messages = response.get("messages", [])
            # First message is the parent; skip it
            return messages[1:] if len(messages) > 1 else []
        except SlackApiError as e:
            logger.error("Failed to fetch thread %s: %s", thread_ts, e.response["error"])
            return []

    def get_user_info(self, user_id: str) -> Optional[Dict]:
        """Fetch Slack user profile."""
        try:
            response = self._client.users_info(user=user_id)
            return response.get("user")
        except SlackApiError as e:
            logger.error("Failed to fetch user %s: %s", user_id, e.response["error"])
            return None

    def list_channels(self, limit: int = 200) -> List[Dict]:
        """List all public channels the bot has access to."""
        try:
            response = self._client.conversations_list(
                types="public_channel,private_channel", limit=limit
            )
            return response.get("channels", [])
        except SlackApiError as e:
            logger.error("Failed to list channels: %s", e.response["error"])
            return []

    def add_reaction(self, channel: str, ts: str, name: str) -> bool:
        """Add an emoji reaction to a message."""
        try:
            self._client.reactions_add(channel=channel, timestamp=ts, name=name)
            return True
        except SlackApiError as e:
            if e.response.get("error") != "already_reacted":
                logger.error("Failed to add reaction to %s/%s: %s", channel, ts, e.response["error"])
            return False
