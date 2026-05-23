"""Tests for reminder recipient selection."""

from types import SimpleNamespace

from src.agents.reminder import ReminderAgent


class TestReminderTargets:
    def test_prefers_assigned_user(self):
        agent = ReminderAgent.__new__(ReminderAgent)
        agent._settings = SimpleNamespace(daily_summary_target_user_id="ULEADER")
        item = SimpleNamespace(assigned_to_user_id="UASSIGNEE")

        assert agent._resolve_target_user_id(item) == "UASSIGNEE"

    def test_falls_back_to_summary_target(self):
        agent = ReminderAgent.__new__(ReminderAgent)
        agent._settings = SimpleNamespace(daily_summary_target_user_id="ULEADER")
        item = SimpleNamespace(assigned_to_user_id=None)

        assert agent._resolve_target_user_id(item) == "ULEADER"

    def test_returns_none_without_targets(self):
        agent = ReminderAgent.__new__(ReminderAgent)
        agent._settings = SimpleNamespace(daily_summary_target_user_id="")
        item = SimpleNamespace(assigned_to_user_id=None)

        assert agent._resolve_target_user_id(item) is None