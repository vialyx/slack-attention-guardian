"""
Jira Cloud API client.

Uses basic auth (email + API token) with the REST API v3.
Supports creating tickets, searching for duplicates, and linking Slack threads.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

import httpx

from src.config import get_settings

logger = logging.getLogger(__name__)

_PRIORITY_MAP = {
    "critical": "Highest",
    "high": "High",
    "medium": "Medium",
    "low": "Low",
    "minimal": "Lowest",
}


class JiraClient:
    def __init__(self) -> None:
        settings = get_settings()
        self._base_url = settings.jira_base_url.rstrip("/")
        self._project_key = settings.jira_project_key
        self._auth = (settings.jira_email, settings.jira_api_token)
        self._headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }

    def _request(
        self, method: str, path: str, **kwargs
    ) -> Optional[Dict[str, Any]]:
        url = f"{self._base_url}/rest/api/3{path}"
        try:
            response = httpx.request(
                method,
                url,
                auth=self._auth,
                headers=self._headers,
                timeout=15.0,
                **kwargs,
            )
            response.raise_for_status()
            if response.content:
                return response.json()
            return {}
        except httpx.HTTPStatusError as e:
            logger.error("Jira API error %s %s: %s", method, path, e.response.text)
            return None
        except httpx.RequestError as e:
            logger.error("Jira request error %s %s: %s", method, path, e)
            return None

    def create_issue(
        self,
        title: str,
        description: str,
        priority: str = "Medium",
        labels: Optional[List[str]] = None,
        assignee_account_id: Optional[str] = None,
    ) -> Optional[str]:
        """
        Create a Jira issue and return its key (e.g. 'ENG-123').
        Returns None on failure.
        """
        jira_priority = _PRIORITY_MAP.get(priority.lower(), "Medium")
        fields: Dict[str, Any] = {
            "project": {"key": self._project_key},
            "summary": title,
            "description": {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": description}],
                    }
                ],
            },
            "issuetype": {"name": "Task"},
            "priority": {"name": jira_priority},
        }
        if labels:
            fields["labels"] = labels
        if assignee_account_id:
            fields["assignee"] = {"accountId": assignee_account_id}

        payload = {"fields": fields}
        result = self._request("POST", "/issue", json=payload)
        if result:
            key = result.get("key")
            logger.info("Jira issue created: %s", key)
            return key
        return None

    def search_duplicates(self, title: str, limit: int = 5) -> List[Dict]:
        """Search for existing issues with a similar title (JQL text search)."""
        jql = f'project = "{self._project_key}" AND summary ~ "{title}" ORDER BY created DESC'
        result = self._request(
            "GET",
            "/search",
            params={"jql": jql, "maxResults": limit, "fields": "summary,status,key"},
        )
        if result:
            return result.get("issues", [])
        return []

    def add_comment(self, issue_key: str, comment: str) -> bool:
        """Add a comment to an existing Jira issue."""
        payload = {
            "body": {
                "type": "doc",
                "version": 1,
                "content": [
                    {
                        "type": "paragraph",
                        "content": [{"type": "text", "text": comment}],
                    }
                ],
            }
        }
        result = self._request("POST", f"/issue/{issue_key}/comment", json=payload)
        return result is not None

    def get_issue(self, issue_key: str) -> Optional[Dict]:
        """Fetch a Jira issue by key."""
        return self._request("GET", f"/issue/{issue_key}")
