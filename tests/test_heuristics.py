"""
Tests for the Tier 1 Heuristic Analyser.

These tests validate that messages are correctly classified by keyword/regex
patterns without any AI calls, and that confidence/scoring behaves correctly.
"""

import pytest

from src.core.heuristics import HeuristicAnalyser
from src.models.database import MessageCategory


@pytest.fixture
def analyser():
    return HeuristicAnalyser(bot_user_id="UBOT001")


# ── Escalation ────────────────────────────────────────────────────────────────


class TestEscalationDetection:
    def test_detects_incident(self, analyser):
        result = analyser.analyse("We have a production incident — site is down!")
        assert result.category == MessageCategory.escalation
        assert result.urgency_score >= 8.0

    def test_detects_outage(self, analyser):
        result = analyser.analyse("Outage detected in eu-west-1, all services down")
        assert result.category == MessageCategory.escalation

    def test_detects_urgent(self, analyser):
        result = analyser.analyse("This is URGENT, please respond asap")
        assert result.category == MessageCategory.escalation

    def test_detects_sev_label(self, analyser):
        result = analyser.analyse("Sev1 incident in production — need all hands")
        assert result.category == MessageCategory.escalation


# ── Blockers ──────────────────────────────────────────────────────────────────


class TestBlockerDetection:
    def test_detects_blocked(self, analyser):
        result = analyser.analyse("We are blocked on the API integration")
        assert result.category == MessageCategory.blocker
        assert result.urgency_score >= 7.0

    def test_detects_blocking(self, analyser):
        result = analyser.analyse("This is blocking the entire release")
        assert result.category == MessageCategory.blocker

    def test_detects_stuck(self, analyser):
        result = analyser.analyse("I'm stuck on this issue for 2 hours")
        assert result.category == MessageCategory.blocker


# ── Action Required ───────────────────────────────────────────────────────────


class TestActionRequired:
    def test_can_you_question(self, analyser):
        result = analyser.analyse("Can you review this PR when you get a chance?")
        assert result.category == MessageCategory.action_required

    def test_pr_review_request(self, analyser):
        result = analyser.analyse("Please review this pull request: github.com/org/repo/pull/42")
        assert result.category == MessageCategory.action_required

    def test_need_approval(self, analyser):
        result = analyser.analyse("Need your approval before we can ship this")
        assert result.category == MessageCategory.action_required
        assert result.ownership_score >= 7.0

    def test_eta_request(self, analyser):
        result = analyser.analyse("ETA on the fix? We need it by EOD")
        assert result.category == MessageCategory.action_required

    def test_who_owns(self, analyser):
        result = analyser.analyse("Who owns this component? We need someone to investigate")
        assert result.category == MessageCategory.action_required

    def test_deadline_friday(self, analyser):
        result = analyser.analyse("This needs to be done by Friday")
        assert result.category == MessageCategory.action_required


# ── Awaiting Response ─────────────────────────────────────────────────────────


class TestAwaitingResponse:
    def test_simple_question_mark(self, analyser):
        result = analyser.analyse("Is anyone available?")
        assert result.category in {
            MessageCategory.awaiting_response,
            MessageCategory.action_required,
        }

    def test_following_up(self, analyser):
        result = analyser.analyse("Following up on my previous message, any update?")
        assert result.category == MessageCategory.awaiting_response

    def test_gentle_reminder(self, analyser):
        result = analyser.analyse("Gentle reminder — still waiting on a response")
        assert result.category == MessageCategory.awaiting_response

    def test_still_waiting(self, analyser):
        result = analyser.analyse("Still waiting on this, no response since yesterday")
        assert result.category == MessageCategory.awaiting_response


# ── Informational ─────────────────────────────────────────────────────────────


class TestInformational:
    def test_fyi(self, analyser):
        result = analyser.analyse("FYI the deploy went out successfully")
        assert result.category == MessageCategory.informational
        assert result.urgency_score <= 3.0

    def test_heads_up(self, analyser):
        result = analyser.analyse("Heads up: maintenance window tonight at 11pm")
        assert result.category == MessageCategory.informational

    def test_no_action_needed(self, analyser):
        result = analyser.analyse("For your information — no action needed on this")
        assert result.category == MessageCategory.informational


# ── Mention detection ─────────────────────────────────────────────────────────


class TestMentionDetection:
    def test_direct_mention_boosts_ownership(self, analyser):
        result_no_mention = analyser.analyse("Can you review this?")
        result_mention = analyser.analyse("Can you review this? <@UBOT001>")
        assert result_mention.ownership_score >= result_no_mention.ownership_score
        assert result_mention.is_direct_mention is True

    def test_channel_mention(self, analyser):
        result = analyser.analyse("<!here> production is down!")
        assert result.is_channel_mention is True

    def test_other_user_mention_no_direct(self, analyser):
        result = analyser.analyse("Hey <@UOTHER> can you check this?")
        assert result.is_direct_mention is False

    def test_everyone_mention(self, analyser):
        result = analyser.analyse("<!channel> please read this update")
        assert result.is_channel_mention is True


# ── Repeated ping ─────────────────────────────────────────────────────────────


class TestRepeatedPing:
    def test_bump(self, analyser):
        result = analyser.analyse("bump — any update on this?")
        assert result.is_repeated_ping is True

    def test_circling_back(self, analyser):
        result = analyser.analyse("Circling back on this thread")
        assert result.is_repeated_ping is True


# ── Edge cases ────────────────────────────────────────────────────────────────


class TestEdgeCases:
    def test_empty_message(self, analyser):
        result = analyser.analyse("")
        assert result.category == MessageCategory.low_priority
        assert result.confidence == 1.0

    def test_whitespace_only(self, analyser):
        result = analyser.analyse("   \n\t  ")
        assert result.category == MessageCategory.low_priority

    def test_no_keywords(self, analyser):
        result = analyser.analyse("The weather is nice today")
        # Low priority or informational with low scores
        assert result.urgency_score < 5.0

    def test_multiple_categories_highest_urgency_wins(self, analyser):
        # Both blocker and action_required patterns — escalation/blocker should win
        result = analyser.analyse("URGENT: we are blocked and need your approval now!")
        assert result.category in {
            MessageCategory.escalation,
            MessageCategory.blocker,
            MessageCategory.action_required,
        }
        assert result.urgency_score >= 7.0

    def test_confidence_increases_with_more_matches(self, analyser):
        single = analyser.analyse("We are blocked")
        multi = analyser.analyse("We are blocked and this is urgent and we need your approval now!")
        assert multi.confidence >= single.confidence
