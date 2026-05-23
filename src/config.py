"""
Application configuration using Pydantic Settings.
All values are read from environment variables or a .env file.
"""

from __future__ import annotations

from functools import lru_cache
from typing import List, Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────
    app_env: str = "development"
    log_level: str = "INFO"
    secret_key: str = "change-me"

    # ── Slack ─────────────────────────────────
    slack_bot_token: str = ""
    slack_app_token: str = ""
    slack_signing_secret: str = ""
    slack_bot_user_id: str = ""

    # ── LLM ───────────────────────────────────
    openai_api_key: str = ""
    openai_tier2_model: str = "gpt-4o-mini"
    openai_tier3_model: str = "gpt-4o"

    # ── Jira ──────────────────────────────────
    jira_base_url: str = ""
    jira_email: str = ""
    jira_api_token: str = ""
    jira_project_key: str = "ENG"
    jira_mode: str = "approval"  # "auto" | "approval"

    # ── Database ──────────────────────────────
    database_url: str = "sqlite:///./data/guardian.db"

    # ── Redis ─────────────────────────────────
    redis_url: Optional[str] = None

    # ── User / Timezone ───────────────────────
    user_timezone: str = "UTC"
    work_hours_start: int = 9
    work_hours_end: int = 18
    watched_user_ids: str = ""  # comma-separated

    @property
    def watched_user_id_list(self) -> List[str]:
        if not self.watched_user_ids:
            return []
        return [uid.strip() for uid in self.watched_user_ids.split(",") if uid.strip()]

    # ── SLA Thresholds (minutes) ──────────────
    sla_urgent_minutes: int = 15
    sla_normal_minutes: int = 60
    sla_low_minutes: int = 240
    sla_next_morning_minutes: int = 480

    # ── Daily Summary ─────────────────────────
    daily_summary_hour: int = 8
    daily_summary_minute: int = 30
    daily_summary_target_user_id: str = ""

    # ── Cost Controls ─────────────────────────
    max_ai_calls_per_hour: int = 100
    tier1_confidence_threshold: float = 0.80
    tier2_confidence_threshold: float = 0.65

    @field_validator("jira_mode")
    @classmethod
    def validate_jira_mode(cls, v: str) -> str:
        if v not in ("auto", "approval"):
            raise ValueError("jira_mode must be 'auto' or 'approval'")
        return v

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        if v.upper() not in allowed:
            raise ValueError(f"log_level must be one of {allowed}")
        return v.upper()


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the cached application settings singleton."""
    return Settings()
