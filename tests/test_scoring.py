"""
Tests for the Attention Scoring model.
"""

import pytest

from src.core.scoring import compute_attention_score, sla_tier_for_score
from src.models.database import MessageCategory


class TestComputeAttentionScore:
    def test_escalation_high_urgency(self):
        score = compute_attention_score(
            urgency_score=9.0,
            ownership_score=8.0,
            category=MessageCategory.escalation,
        )
        assert score >= 8.0

    def test_low_priority_low_score(self):
        score = compute_attention_score(
            urgency_score=1.0,
            ownership_score=1.0,
            category=MessageCategory.low_priority,
        )
        assert score <= 1.0

    def test_sla_breach_increases_score(self):
        base = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
            age_minutes=30,
            sla_minutes=60,
        )
        breached = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
            age_minutes=120,
            sla_minutes=60,
        )
        assert breached > base

    def test_direct_mention_boosts_score(self):
        without = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
        )
        with_mention = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
            is_direct_mention=True,
        )
        assert with_mention > without

    def test_fatigue_dampens_score(self):
        no_reminders = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
            reminder_count=0,
        )
        many_reminders = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.action_required,
            reminder_count=10,
        )
        assert many_reminders < no_reminders

    def test_score_clamped_0_to_10(self):
        high = compute_attention_score(
            urgency_score=10.0,
            ownership_score=10.0,
            category=MessageCategory.escalation,
            is_direct_mention=True,
        )
        assert 0.0 <= high <= 10.0

        low = compute_attention_score(
            urgency_score=0.0,
            ownership_score=0.0,
            category=MessageCategory.low_priority,
        )
        assert 0.0 <= low <= 10.0

    def test_informational_lower_than_escalation(self):
        info = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.informational,
        )
        escalation = compute_attention_score(
            urgency_score=5.0,
            ownership_score=5.0,
            category=MessageCategory.escalation,
        )
        assert escalation > info

    def test_clamps_out_of_range_inputs(self):
        # Should not raise or return out-of-range values
        score = compute_attention_score(
            urgency_score=999.0,
            ownership_score=-5.0,
            category=MessageCategory.blocker,
        )
        assert 0.0 <= score <= 10.0


class TestSLATierForScore:
    def test_urgent_tier(self):
        assert sla_tier_for_score(9.0) == "urgent"
        assert sla_tier_for_score(8.0) == "urgent"

    def test_normal_tier(self):
        assert sla_tier_for_score(7.9) == "normal"
        assert sla_tier_for_score(5.0) == "normal"

    def test_low_tier(self):
        assert sla_tier_for_score(4.9) == "low"
        assert sla_tier_for_score(2.0) == "low"

    def test_minimal_tier(self):
        assert sla_tier_for_score(1.9) == "minimal"
        assert sla_tier_for_score(0.0) == "minimal"
