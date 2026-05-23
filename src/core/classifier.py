"""
Multi-tier classification pipeline.

Tier 1 → Heuristics  (cheap, no API calls)
Tier 2 → Lightweight LLM (gpt-4o-mini / small model)
Tier 3 → Premium LLM (gpt-4o) — only for high-value, ambiguous messages

Each tier only fires if the previous tier's confidence is below threshold.
"""

from __future__ import annotations

import logging
from typing import Optional

from src.config import get_settings
from src.core.heuristics import HeuristicAnalyser
from src.core.scoring import compute_attention_score
from src.models.database import MessageCategory, ProcessingTier
from src.models.schemas import ClassificationResult, SlackMessageEvent

logger = logging.getLogger(__name__)


class AttentionClassifier:
    """
    Orchestrates the three-tier classification pipeline.

    Usage:
        classifier = AttentionClassifier(llm_client=..., cost_repo=...)
        result = classifier.classify(event)
    """

    def __init__(self, llm_client=None, cost_repo=None) -> None:
        settings = get_settings()
        self._analyser = HeuristicAnalyser(bot_user_id=settings.slack_bot_user_id)
        self._llm = llm_client
        self._cost_repo = cost_repo
        self._t1_threshold = settings.tier1_confidence_threshold
        self._t2_threshold = settings.tier2_confidence_threshold

    def classify(
        self,
        event: SlackMessageEvent,
        age_minutes: float = 0.0,
        sla_minutes: int = 60,
        reminder_count: int = 0,
    ) -> ClassificationResult:
        text = event.text or ""

        # ── Tier 1: Heuristics ────────────────────────────────────────────────
        hr = self._analyser.analyse(text)
        logger.debug(
            "Tier1 result: category=%s confidence=%.2f",
            hr.category,
            hr.confidence,
        )

        if hr.confidence >= self._t1_threshold:
            attention = compute_attention_score(
                urgency_score=hr.urgency_score,
                ownership_score=hr.ownership_score,
                category=hr.category,
                age_minutes=age_minutes,
                sla_minutes=sla_minutes,
                reminder_count=reminder_count,
                is_direct_mention=hr.is_direct_mention,
            )
            if self._cost_repo:
                self._cost_repo.record_avoided_call(ProcessingTier.tier2)
                self._cost_repo.record_avoided_call(ProcessingTier.tier3)
            return ClassificationResult(
                category=hr.category,
                confidence=hr.confidence,
                urgency_score=hr.urgency_score,
                ownership_score=hr.ownership_score,
                attention_score=attention,
                processing_tier=ProcessingTier.tier1,
                detected_keywords=hr.detected_keywords,
                jira_candidate=(hr.category == MessageCategory.jira_candidate),
            )

        # ── Tier 2: Lightweight LLM ───────────────────────────────────────────
        if self._llm:
            try:
                t2_result = self._llm.classify_tier2(text)
                logger.debug(
                    "Tier2 result: category=%s confidence=%.2f",
                    t2_result.get("category"),
                    t2_result.get("confidence", 0.0),
                )
                if t2_result.get("confidence", 0.0) >= self._t2_threshold:
                    category = _parse_category(t2_result.get("category", ""))
                    urgency = float(t2_result.get("urgency_score", hr.urgency_score))
                    ownership = float(t2_result.get("ownership_score", hr.ownership_score))
                    attention = compute_attention_score(
                        urgency_score=urgency,
                        ownership_score=ownership,
                        category=category,
                        age_minutes=age_minutes,
                        sla_minutes=sla_minutes,
                        reminder_count=reminder_count,
                        is_direct_mention=hr.is_direct_mention,
                    )
                    if self._cost_repo:
                        self._cost_repo.record_avoided_call(ProcessingTier.tier3)
                    return ClassificationResult(
                        category=category,
                        confidence=float(t2_result.get("confidence", 0.0)),
                        urgency_score=urgency,
                        ownership_score=ownership,
                        attention_score=attention,
                        processing_tier=ProcessingTier.tier2,
                        detected_keywords=hr.detected_keywords,
                        reasoning=t2_result.get("reasoning"),
                        jira_candidate=t2_result.get("jira_candidate", False),
                    )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Tier2 classification failed: %s", exc)

        # ── Tier 3: Premium LLM ───────────────────────────────────────────────
        if self._llm:
            try:
                t3_result = self._llm.classify_tier3(text)
                logger.debug("Tier3 result: %s", t3_result)
                category = _parse_category(t3_result.get("category", ""))
                urgency = float(t3_result.get("urgency_score", hr.urgency_score))
                ownership = float(t3_result.get("ownership_score", hr.ownership_score))
                attention = compute_attention_score(
                    urgency_score=urgency,
                    ownership_score=ownership,
                    category=category,
                    age_minutes=age_minutes,
                    sla_minutes=sla_minutes,
                    reminder_count=reminder_count,
                    is_direct_mention=hr.is_direct_mention,
                )
                return ClassificationResult(
                    category=category,
                    confidence=float(t3_result.get("confidence", 0.5)),
                    urgency_score=urgency,
                    ownership_score=ownership,
                    attention_score=attention,
                    processing_tier=ProcessingTier.tier3,
                    detected_keywords=hr.detected_keywords,
                    reasoning=t3_result.get("reasoning"),
                    due_date_hint=t3_result.get("due_date_hint"),
                    jira_candidate=t3_result.get("jira_candidate", False),
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("Tier3 classification failed: %s", exc)

        # Fallback: use Tier 1 result even if low confidence
        attention = compute_attention_score(
            urgency_score=hr.urgency_score,
            ownership_score=hr.ownership_score,
            category=hr.category,
            age_minutes=age_minutes,
            sla_minutes=sla_minutes,
            reminder_count=reminder_count,
            is_direct_mention=hr.is_direct_mention,
        )
        return ClassificationResult(
            category=hr.category,
            confidence=hr.confidence,
            urgency_score=hr.urgency_score,
            ownership_score=hr.ownership_score,
            attention_score=attention,
            processing_tier=ProcessingTier.tier1,
            detected_keywords=hr.detected_keywords,
        )


def _parse_category(raw: str) -> MessageCategory:
    """Safely parse an LLM-returned category string."""
    try:
        return MessageCategory(raw)
    except ValueError:
        return MessageCategory.unclassified
