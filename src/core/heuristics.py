"""
Tier 1 — Cheap Deterministic Filtering.

Uses keyword matching, regex patterns, and lightweight heuristics to classify
messages without any AI calls. Aims to handle 80–95% of messages cheaply.

Returns a HeuristicResult with a confidence score. If confidence is above
the configured threshold (default 0.80), no further AI tiers are invoked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from src.models.database import MessageCategory


# ── Pattern definitions ────────────────────────────────────────────────────────

# Each entry: (compiled_regex, category, urgency_bump, ownership_bump)
_PATTERNS: List[Tuple[re.Pattern, MessageCategory, float, float]] = []


def _p(pattern: str, category: MessageCategory, urgency: float, ownership: float) -> None:
    _PATTERNS.append((re.compile(pattern, re.IGNORECASE), category, urgency, ownership))


# Escalation / incidents
_p(r"\b(incident|outage|down|sev\s*[0-9]|p[0-9]\s+incident|production\s+issue|prod\s+down|on\s*fire)\b",
   MessageCategory.escalation, 9.0, 5.0)
_p(r"\b(escalat(e|ed|ion)|urgent|critical|immediately|asap|right\s+now|emergency)\b",
   MessageCategory.escalation, 8.5, 5.0)

# Blockers
_p(r"\b(block(ed|ing|er)|stall(ed)?|stuck|can'?t\s+proceed|waiting\s+on\s+you)\b",
   MessageCategory.blocker, 8.0, 6.0)

# Action required — direct asks
_p(r"\b(can\s+you|could\s+you|please|would\s+you|do\s+you\s+mind)\b.*\?",
   MessageCategory.action_required, 6.0, 7.0)
_p(r"\b(review\s+(this|the|my|our)\s+(pr|pull\s+request|code|diff|change))\b",
   MessageCategory.action_required, 6.5, 7.5)
_p(r"\b(need\s+(your|someone('s)?|a)\s+(approval|review|sign-?off|help|input|feedback))\b",
   MessageCategory.action_required, 7.0, 8.0)
_p(r"\b(lgtm|approved?|ship\s+it|merge\s+it)\b",
   MessageCategory.action_required, 4.0, 4.0)
_p(r"\b(assign(ed)?\s+to\s+you|tagged\s+you|ping(ing)?\s+you)\b",
   MessageCategory.action_required, 7.0, 9.0)

# Direct ownership questions
_p(r"\b(who\s+own(s|ed)?|who('s|\s+is)\s+(responsible|on\s+call|the\s+owner)|ownership)\b",
   MessageCategory.action_required, 5.5, 5.0)

# ETA / deadline
_p(r"\b(eta|by\s+(eod|cob|end\s+of\s+(day|week|sprint))|deadline|due\s+by|when\s+will|when\s+can)\b",
   MessageCategory.action_required, 6.0, 5.0)
_p(r"\b(by\s+(monday|tuesday|wednesday|thursday|friday)|by\s+tomorrow)\b",
   MessageCategory.action_required, 6.0, 5.0)

# Awaiting response — unanswered questions
_p(r"\?{1,3}\s*$", MessageCategory.awaiting_response, 4.0, 3.0)
_p(r"\b(any\s+update(s)?|following\s+up|gentle\s+(reminder|ping)|just\s+checking|circle\s+back)\b",
   MessageCategory.awaiting_response, 5.0, 4.0)
_p(r"\b(still\s+(waiting|blocked)|no\s+(response|reply|answer)|anyone\?)\b",
   MessageCategory.awaiting_response, 6.0, 4.0)

# Meeting / follow-up
_p(r"\b(action\s+item|follow.?up|next\s+step|take.?away|todo|to.?do|meeting\s+notes)\b",
   MessageCategory.meeting_followup, 5.0, 4.0)

# Jira / ticket candidate
_p(r"\b(jira\s*ticket|create\s+a?\s+ticket|file\s+a?\s+bug|open\s+an?\s+issue|track\s+(this|it))\b",
   MessageCategory.jira_candidate, 5.0, 3.0)

# PR review requests
_p(r"\bgithub\.com/[^\s]+/pull/\d+\b", MessageCategory.action_required, 6.5, 7.0)
_p(r"\bpr\s*#?\d+\b", MessageCategory.action_required, 6.0, 6.0)

# Low priority / informational
_p(r"\b(fyi|heads\s+up|for\s+your\s+(info|information|awareness)|just\s+so\s+you\s+know|no\s+action\s+needed)\b",
   MessageCategory.informational, 1.0, 0.5)


# ── Mention detection ─────────────────────────────────────────────────────────

_MENTION_RE = re.compile(r"<@([A-Z0-9]+)>")
_CHANNEL_MENTION_RE = re.compile(r"<!(?:here|channel|everyone)>")


def _detect_mentions(text: str, bot_user_id: str) -> Tuple[bool, bool]:
    """
    Returns (is_direct_mention, is_channel_mention).
    A direct mention means the bot/user is @-tagged explicitly.
    """
    user_ids = _MENTION_RE.findall(text)
    is_direct = bot_user_id in user_ids if bot_user_id else bool(user_ids)
    is_channel = bool(_CHANNEL_MENTION_RE.search(text))
    return is_direct, is_channel


# ── Repeated ping detection ───────────────────────────────────────────────────

_REPEATED_PING_RE = re.compile(
    r"\b(reminder|following\s+up|just\s+checking|circling\s+back|bump|ping)\b",
    re.IGNORECASE,
)


def _is_repeated_ping(text: str) -> bool:
    return bool(_REPEATED_PING_RE.search(text))


# ── Result ────────────────────────────────────────────────────────────────────


@dataclass
class HeuristicResult:
    category: MessageCategory
    confidence: float  # 0.0 – 1.0
    urgency_score: float  # 0.0 – 10.0
    ownership_score: float  # 0.0 – 10.0
    detected_keywords: List[str] = field(default_factory=list)
    is_direct_mention: bool = False
    is_channel_mention: bool = False
    is_repeated_ping: bool = False
    due_date_hint: Optional[str] = None


# ── Main analyser ─────────────────────────────────────────────────────────────


class HeuristicAnalyser:
    """
    Runs all Tier-1 regex + keyword checks against a message.

    Scoring:
      - Each matching pattern contributes its urgency/ownership values.
      - A direct mention adds +2 to ownership.
      - Channel mentions add +1.
      - Repeated pings add +1.5 urgency.
      - Confidence is derived from match strength / pattern count.
    """

    def __init__(self, bot_user_id: str = "") -> None:
        self._bot_user_id = bot_user_id

    def analyse(self, text: str) -> HeuristicResult:
        if not text or not text.strip():
            return HeuristicResult(
                category=MessageCategory.low_priority,
                confidence=1.0,
                urgency_score=0.0,
                ownership_score=0.0,
            )

        matched_categories: dict[MessageCategory, Tuple[float, float]] = {}
        detected_keywords: List[str] = []

        for pattern, category, urgency_bump, ownership_bump in _PATTERNS:
            if m := pattern.search(text):
                detected_keywords.append(m.group(0).lower().strip())
                if category not in matched_categories:
                    matched_categories[category] = (0.0, 0.0)
                existing = matched_categories[category]
                matched_categories[category] = (
                    min(existing[0] + urgency_bump, 10.0),
                    min(existing[1] + ownership_bump, 10.0),
                )

        is_direct, is_channel = _detect_mentions(text, self._bot_user_id)
        repeated = _is_repeated_ping(text)

        # Pick the highest-urgency matched category
        if matched_categories:
            best_cat = max(matched_categories, key=lambda c: matched_categories[c][0])
            urgency, ownership = matched_categories[best_cat]
        else:
            best_cat = MessageCategory.low_priority
            urgency, ownership = 1.0, 1.0

        # Adjust for mentions
        if is_direct:
            ownership = min(ownership + 2.0, 10.0)
            urgency = min(urgency + 1.0, 10.0)
        if is_channel:
            urgency = min(urgency + 1.0, 10.0)
        if repeated:
            urgency = min(urgency + 1.5, 10.0)

        # Derive confidence from how many distinct patterns matched
        n_matches = len(matched_categories)
        if n_matches == 0:
            confidence = 0.55  # send to Tier 2
        elif n_matches == 1:
            confidence = 0.75
        else:
            confidence = min(0.85 + (n_matches - 2) * 0.03, 0.97)

        # If no action patterns matched but question mark present → awaiting_response
        if best_cat == MessageCategory.low_priority and text.strip().endswith("?"):
            best_cat = MessageCategory.awaiting_response
            confidence = 0.65
            urgency = max(urgency, 3.0)

        # Informational messages should have lower confidence so they can be
        # overridden by Tier 2/3 if the heuristic is wrong.
        if best_cat == MessageCategory.informational:
            confidence = min(confidence, 0.88)

        return HeuristicResult(
            category=best_cat,
            confidence=confidence,
            urgency_score=round(urgency, 2),
            ownership_score=round(ownership, 2),
            detected_keywords=list(set(detected_keywords)),
            is_direct_mention=is_direct,
            is_channel_mention=is_channel,
            is_repeated_ping=repeated,
        )
