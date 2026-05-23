"""
Memory / Context Agent.

Maintains a compressed thread-level context to avoid repeatedly sending
full Slack history to LLMs. Implements rolling summaries and deduplication.
"""

from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timedelta
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

# Maximum messages to keep in raw context before compressing
_MAX_RAW_MESSAGES = 20
# Maximum characters for a compressed thread context
_MAX_CONTEXT_CHARS = 1500


class ThreadContext:
    """Holds the in-memory context for a single Slack thread."""

    def __init__(self, channel_id: str, thread_ts: str) -> None:
        self.channel_id = channel_id
        self.thread_ts = thread_ts
        self.messages: List[Dict] = []
        self.compressed_summary: Optional[str] = None
        self.last_updated: datetime = datetime.utcnow()
        self._seen_hashes: set = set()

    def add_message(self, user: str, text: str, ts: str) -> bool:
        """
        Add a message to context. Returns False if duplicate (idempotent).
        """
        msg_hash = hashlib.sha256(f"{ts}:{text}".encode()).hexdigest()[:16]
        if msg_hash in self._seen_hashes:
            return False
        self._seen_hashes.add(msg_hash)
        self.messages.append({"user": user, "text": text, "ts": ts})
        self.last_updated = datetime.utcnow()
        return True

    def should_compress(self) -> bool:
        return len(self.messages) >= _MAX_RAW_MESSAGES

    def compress(self) -> str:
        """
        Produce a simple text summary of the thread without LLM calls.
        LLM-based compression is handled by MemoryContextAgent for high-value threads.
        """
        if not self.messages:
            return ""
        lines = [f"[{m['user']}]: {m['text'][:200]}" for m in self.messages[-10:]]
        summary = "\n".join(lines)
        self.compressed_summary = summary
        self.messages = []  # free raw messages
        return summary

    def get_context(self) -> str:
        """Return the current thread context as a string for LLM prompts."""
        parts: List[str] = []
        if self.compressed_summary:
            parts.append(f"[Earlier summary]: {self.compressed_summary}")
        for m in self.messages[-10:]:
            parts.append(f"[{m['user']}]: {m['text'][:300]}")
        context = "\n".join(parts)
        return context[:_MAX_CONTEXT_CHARS]


class MemoryContextAgent:
    """
    Manages thread contexts across all channels.
    Provides context retrieval and compression for the LLM pipeline.
    """

    def __init__(self, llm_client=None) -> None:
        self._contexts: Dict[str, ThreadContext] = {}
        self._llm = llm_client
        self._last_cleanup: datetime = datetime.utcnow()

    def _key(self, channel_id: str, thread_ts: str) -> str:
        return f"{channel_id}:{thread_ts}"

    def record_message(
        self,
        channel_id: str,
        thread_ts: str,
        user: str,
        text: str,
        ts: str,
    ) -> None:
        """Record a message into the thread context."""
        key = self._key(channel_id, thread_ts)
        if key not in self._contexts:
            self._contexts[key] = ThreadContext(channel_id, thread_ts)
        ctx = self._contexts[key]
        ctx.add_message(user, text, ts)

        if ctx.should_compress():
            self._compress_context(ctx)

        self._maybe_cleanup()

    def get_thread_context(self, channel_id: str, thread_ts: str) -> str:
        """Return the compressed context for a thread."""
        key = self._key(channel_id, thread_ts)
        ctx = self._contexts.get(key)
        if not ctx:
            return ""
        return ctx.get_context()

    def _compress_context(self, ctx: ThreadContext) -> None:
        """
        Compress a thread's context. Uses LLM if available, otherwise simple truncation.
        """
        if self._llm:
            raw = ctx.get_context()
            try:
                system = (
                    "Summarise the following Slack thread in 2–3 sentences. "
                    "Focus on: unresolved questions, action items, and blockers. "
                    "Be concise."
                )
                result = self._llm._chat(system, raw, self._llm._tier2_model, max_tokens=150)
                if result and result.get("content"):
                    ctx.compressed_summary = result["content"]
                    ctx.messages = []
                    logger.debug("LLM compressed thread context for %s", ctx.thread_ts)
                    return
            except Exception as exc:  # noqa: BLE001
                logger.warning("LLM context compression failed: %s", exc)
        ctx.compress()

    def _maybe_cleanup(self) -> None:
        """Remove stale contexts (older than 24h) periodically."""
        now = datetime.utcnow()
        if now - self._last_cleanup < timedelta(hours=1):
            return
        stale_keys = [
            k
            for k, ctx in self._contexts.items()
            if now - ctx.last_updated > timedelta(hours=24)
        ]
        for k in stale_keys:
            del self._contexts[k]
        if stale_keys:
            logger.info("Cleaned up %d stale thread contexts", len(stale_keys))
        self._last_cleanup = now

    def build_summary_context(self, messages: list) -> str:
        """
        Build a compressed context string for the daily summary agent
        from a list of message records.
        Uses deduplication and truncation to minimise LLM tokens.
        """
        if not messages:
            return "No messages to summarise."

        # Deduplicate by text hash
        seen: set = set()
        lines: List[str] = []
        for msg in messages:
            h = hashlib.sha256(getattr(msg, "text", "").encode()).hexdigest()[:8]
            if h in seen:
                continue
            seen.add(h)
            cat = getattr(msg, "category", None)
            cat_label = cat.value if cat else "?"
            score = getattr(msg, "attention_score", 0.0)
            text_preview = (getattr(msg, "text", "") or "")[:200]
            lines.append(f"[{cat_label} score={score:.1f}] {text_preview}")
            if len(lines) >= 30:
                break

        return "\n".join(lines)
