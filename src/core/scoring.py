"""
Attention scoring model.

Combines multiple signals into a single 0–10 attention score used to
prioritise what the user should look at first.

Inputs:
  - urgency_score    (0–10) from heuristics / AI
  - ownership_score  (0–10) how directly the user is addressed
  - category         MessageCategory → base weight
  - age_minutes      how old is the item (recency penalty)
  - sla_breach_ratio item_age / sla_minutes → SLA breach multiplier
  - reminder_count   how many reminders already sent (fatigue dampening)
  - is_direct_mention direct @-mention boosts score

Output: attention_score (0–10)
"""

from __future__ import annotations

from src.models.database import MessageCategory

# ── Category base weights ─────────────────────────────────────────────────────

_CATEGORY_WEIGHT: dict[MessageCategory, float] = {
    MessageCategory.escalation: 1.0,
    MessageCategory.blocker: 0.90,
    MessageCategory.action_required: 0.80,
    MessageCategory.awaiting_response: 0.65,
    MessageCategory.jira_candidate: 0.55,
    MessageCategory.meeting_followup: 0.50,
    MessageCategory.informational: 0.20,
    MessageCategory.low_priority: 0.10,
    MessageCategory.unclassified: 0.40,
}


def compute_attention_score(
    urgency_score: float,
    ownership_score: float,
    category: MessageCategory,
    age_minutes: float = 0.0,
    sla_minutes: int = 60,
    reminder_count: int = 0,
    is_direct_mention: bool = False,
) -> float:
    """
    Compute a 0–10 attention score.

    The formula is:
        base = (urgency * 0.5 + ownership * 0.5) * category_weight
        sla_multiplier = 1 + tanh-like growth when SLA is breached
        fatigue_dampener = 1 / (1 + reminder_count * 0.15)
        mention_boost = +1.0 if direct mention
        attention = clamp(base * sla_multiplier * fatigue_dampener + mention_boost, 0, 10)
    """
    urgency_score = max(0.0, min(urgency_score, 10.0))
    ownership_score = max(0.0, min(ownership_score, 10.0))

    weight = _CATEGORY_WEIGHT.get(category, 0.4)
    base = (urgency_score * 0.5 + ownership_score * 0.5) * weight

    # SLA breach multiplier: grows from 1.0 → 2.0 as breach ratio increases
    if sla_minutes > 0 and age_minutes > sla_minutes:
        breach_ratio = age_minutes / sla_minutes
        # Sigmoid-like growth, capped at 2.0
        sla_multiplier = 1.0 + min(breach_ratio - 1.0, 1.0)
    else:
        sla_multiplier = 1.0

    # Fatigue dampener: each previous reminder reduces score slightly
    fatigue = 1.0 / (1.0 + reminder_count * 0.15)

    score = base * sla_multiplier * fatigue

    if is_direct_mention:
        score += 1.0

    return round(min(max(score, 0.0), 10.0), 2)


def sla_tier_for_score(attention_score: float) -> str:
    """Map attention score → SLA tier label."""
    if attention_score >= 8.0:
        return "urgent"
    if attention_score >= 5.0:
        return "normal"
    if attention_score >= 2.0:
        return "low"
    return "minimal"
