"""
LLM client with cost-tracking for Tier 2 and Tier 3 classification.

Tier 2 — lightweight model (gpt-4o-mini): used for medium-confidence tasks.
Tier 3 — premium model (gpt-4o): used for high-value reasoning.

Token costs are tracked per call for the AI cost metrics dashboard.
All prompts use compressed context windows to minimise token usage.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from src.config import get_settings

logger = logging.getLogger(__name__)

# USD cost per 1K tokens (approximate, adjust as needed)
_TIER2_INPUT_COST = 0.00015   # gpt-4o-mini input
_TIER2_OUTPUT_COST = 0.0006   # gpt-4o-mini output
_TIER3_INPUT_COST = 0.005     # gpt-4o input
_TIER3_OUTPUT_COST = 0.015    # gpt-4o output

_CATEGORY_VALUES = (
    "action_required | awaiting_response | informational | blocker | "
    "escalation | meeting_followup | jira_candidate | low_priority | unclassified"
)

_TIER2_SYSTEM = (
    "You are a concise Slack message classifier. "
    "Classify the message into exactly one category and output ONLY valid JSON. "
    f"Categories: {_CATEGORY_VALUES}. "
    "JSON keys: category (string), confidence (0.0–1.0), "
    "urgency_score (0–10), ownership_score (0–10), "
    "jira_candidate (bool), reasoning (one sentence)."
)

_TIER3_SYSTEM = (
    "You are an expert engineering communication analyst acting as an AI chief-of-staff. "
    "Analyse the Slack message and classify it with full reasoning. "
    "Output ONLY valid JSON with keys: "
    "category (string from the list below), confidence (0.0–1.0), "
    "urgency_score (0–10), ownership_score (0–10), "
    "jira_candidate (bool), due_date_hint (string or null), "
    "reasoning (2–3 sentences explaining your classification). "
    f"Valid categories: {_CATEGORY_VALUES}."
)


class LLMClient:
    """OpenAI-backed LLM client for Tier 2 and Tier 3 classification."""

    def __init__(self, cost_repo=None) -> None:
        settings = get_settings()
        self._tier2_model = settings.openai_tier2_model
        self._tier3_model = settings.openai_tier3_model
        self._cost_repo = cost_repo
        self._client = self._build_client(settings.openai_api_key)

    @staticmethod
    def _build_client(api_key: str):
        try:
            from openai import OpenAI  # lazy import to avoid mandatory dep

            if api_key:
                return OpenAI(api_key=api_key)
        except ImportError:
            logger.warning("openai package not installed — LLM tiers disabled")
        return None

    def _chat(
        self,
        system: str,
        user_message: str,
        model: str,
        max_tokens: int = 256,
    ) -> Optional[Dict[str, Any]]:
        if not self._client:
            return None
        try:
            response = self._client.chat.completions.create(
                model=model,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": user_message[:2000]},  # cap context
                ],
                max_tokens=max_tokens,
                temperature=0.1,  # low temp for determinism
                response_format={"type": "json_object"},
            )
            usage = response.usage
            return {
                "content": response.choices[0].message.content,
                "prompt_tokens": usage.prompt_tokens if usage else 0,
                "completion_tokens": usage.completion_tokens if usage else 0,
            }
        except Exception as exc:  # noqa: BLE001
            logger.error("LLM call failed (%s): %s", model, exc)
            return None

    def _parse_json(self, raw: Optional[str]) -> Dict[str, Any]:
        if not raw:
            return {}
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("Failed to parse LLM JSON: %s", raw[:200])
            return {}

    def classify_tier2(self, text: str) -> Dict[str, Any]:
        """Classify with the lightweight model (Tier 2)."""
        raw = self._chat(_TIER2_SYSTEM, text, self._tier2_model, max_tokens=200)
        if not raw:
            return {}
        result = self._parse_json(raw["content"])
        if self._cost_repo:
            pt = raw["prompt_tokens"]
            ct = raw["completion_tokens"]
            cost = (pt / 1000 * _TIER2_INPUT_COST) + (ct / 1000 * _TIER2_OUTPUT_COST)
            from src.models.database import ProcessingTier
            self._cost_repo.record_call(
                ProcessingTier.tier2, self._tier2_model, pt, ct, cost
            )
        return result

    def classify_tier3(self, text: str) -> Dict[str, Any]:
        """Classify with the premium model (Tier 3)."""
        raw = self._chat(_TIER3_SYSTEM, text, self._tier3_model, max_tokens=400)
        if not raw:
            return {}
        result = self._parse_json(raw["content"])
        if self._cost_repo:
            pt = raw["prompt_tokens"]
            ct = raw["completion_tokens"]
            cost = (pt / 1000 * _TIER3_INPUT_COST) + (ct / 1000 * _TIER3_OUTPUT_COST)
            from src.models.database import ProcessingTier
            self._cost_repo.record_call(
                ProcessingTier.tier3, self._tier3_model, pt, ct, cost
            )
        return result

    def generate_summary(self, context: str) -> str:
        """
        Generate a daily executive summary from compressed context.
        Uses Tier 3 model since this is a high-value operation.
        """
        system = (
            "You are an engineering chief-of-staff assistant. "
            "Generate a concise daily executive summary in Markdown from the provided "
            "Slack activity data. Include sections: "
            "## Important Unresolved Items, ## Action Items Assigned to You, "
            "## High-Risk Conversations, ## PRs Waiting Review, "
            "## Jira-Worthy Tasks, ## Team Sentiment. "
            "Be brief, actionable, and prioritised. Maximum 500 words."
        )
        raw = self._chat(system, context[:3000], self._tier3_model, max_tokens=800)
        if raw and raw.get("content"):
            if self._cost_repo:
                pt = raw["prompt_tokens"]
                ct = raw["completion_tokens"]
                cost = (pt / 1000 * _TIER3_INPUT_COST) + (ct / 1000 * _TIER3_OUTPUT_COST)
                from src.models.database import ProcessingTier
                self._cost_repo.record_call(
                    ProcessingTier.tier3, self._tier3_model, pt, ct, cost
                )
            return raw["content"]
        return "*(Summary generation failed — check AI configuration)*"

    def draft_jira_ticket(self, slack_thread: str) -> Dict[str, Any]:
        """
        Draft a Jira ticket from a Slack thread.
        Uses Tier 3 model since ticket creation is high-value.
        """
        system = (
            "You are a Jira ticket creator. Given a Slack thread, extract the key information "
            "and output ONLY valid JSON with keys: title (string), description (string), "
            "priority (Critical|High|Medium|Low), labels (list of strings), "
            "acceptance_criteria (string or null)."
        )
        raw = self._chat(system, slack_thread[:3000], self._tier3_model, max_tokens=600)
        if not raw:
            return {}
        result = self._parse_json(raw["content"])
        if self._cost_repo and raw:
            pt = raw.get("prompt_tokens", 0)
            ct = raw.get("completion_tokens", 0)
            cost = (pt / 1000 * _TIER3_INPUT_COST) + (ct / 1000 * _TIER3_OUTPUT_COST)
            from src.models.database import ProcessingTier
            self._cost_repo.record_call(
                ProcessingTier.tier3, self._tier3_model, pt, ct, cost
            )
        return result
