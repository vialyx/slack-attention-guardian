"""Tests for Jira approval flow helpers."""

from src.agents.jira_action import JiraActionAgent


class TestJiraApprovalBlocks:
    def test_build_approval_blocks_contains_expected_actions(self):
        agent = JiraActionAgent.__new__(JiraActionAgent)

        blocks = agent._build_approval_blocks(42, "Fallback text")

        assert len(blocks) == 2
        assert blocks[0]["type"] == "section"
        action_ids = [element["action_id"] for element in blocks[1]["elements"]]
        assert action_ids == ["jira_approve_42", "jira_reject_42"]
