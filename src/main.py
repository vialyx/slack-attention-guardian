"""
Slack Attention Guardian — FastAPI Application Entry Point.

Exposes:
  POST /slack/events          — Slack Events API webhook
  POST /slack/interactions    — Slack interactive payloads (button clicks)
  GET  /health                — Health check
  GET  /api/v1/items          — List pending action items (admin)
  GET  /api/v1/metrics        — AI cost metrics
  POST /api/v1/summary/trigger — Trigger manual daily summary
  POST /api/v1/jira/{id}/approve — Approve a pending Jira ticket
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import time
from contextlib import asynccontextmanager
from typing import Any, Dict, List
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from src.agents.attention_classifier import AttentionClassifierAgent
from src.agents.daily_summary import DailySummaryAgent
from src.agents.jira_action import JiraActionAgent
from src.agents.reminder import ReminderAgent
from src.agents.slack_listener import SlackListenerAgent
from src.config import get_settings
from src.integrations.jira_client import JiraClient
from src.integrations.llm_client import LLMClient
from src.integrations.slack_client import SlackClient
from src.models.database import get_db, init_db
from src.models.schemas import (
    ActionItemResponse,
    CostMetricResponse,
    DailySummaryResponse,
    HealthResponse,
)
from src.repositories.action_item_repo import ActionItemRepository
from src.repositories.support_repos import AICostMetricRepository
from src.utils.logging import configure_logging

logger = logging.getLogger(__name__)

# ── Lifespan (startup / shutdown) ─────────────────────────────────────────────


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    configure_logging(settings.log_level)
    logger.info("Starting Slack Attention Guardian (env=%s)", settings.app_env)

    # Initialise database
    init_db()

    # Start scheduler
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    scheduler = AsyncIOScheduler()
    app.state.scheduler = scheduler

    # ── Reminder tick every 5 minutes ─────────────────────────────────────────
    def _reminder_tick():
        from src.models.database import SessionLocal
        db = SessionLocal()
        try:
            slack = SlackClient()
            agent = ReminderAgent(db, slack_client=slack)
            sent = agent.tick()
            if sent:
                logger.info("Reminder tick: %d reminders sent", sent)
        finally:
            db.close()

    scheduler.add_job(_reminder_tick, "interval", minutes=5, id="reminder_tick")

    # ── Daily summary ──────────────────────────────────────────────────────────
    def _daily_summary():
        from src.models.database import SessionLocal
        db = SessionLocal()
        try:
            slack = SlackClient()
            llm = LLMClient() if settings.openai_api_key else None
            agent = DailySummaryAgent(db, slack_client=slack, llm_client=llm)
            agent.run()
        finally:
            db.close()

    scheduler.add_job(
        _daily_summary,
        "cron",
        hour=settings.daily_summary_hour,
        minute=settings.daily_summary_minute,
        id="daily_summary",
    )

    scheduler.start()
    logger.info("Scheduler started")

    yield  # ── application runs ──────────────────────────────────────────────

    scheduler.shutdown(wait=False)
    logger.info("Scheduler stopped")


# ── App ───────────────────────────────────────────────────────────────────────

app = FastAPI(
    title="Slack Attention Guardian",
    description="Lightweight autonomous AI agent for Slack attention management.",
    version="1.0.0",
    lifespan=lifespan,
)

# ── Dependency helpers ────────────────────────────────────────────────────────


def _get_llm() -> LLMClient | None:
    settings = get_settings()
    if settings.openai_api_key:
        return LLMClient()
    return None


# ── Slack signature verification ──────────────────────────────────────────────


def _verify_slack_signature(request: Request, body: bytes) -> None:
    settings = get_settings()
    if not settings.slack_signing_secret:
        return  # Skip in development

    ts = request.headers.get("X-Slack-Request-Timestamp", "")
    signature = request.headers.get("X-Slack-Signature", "")

    # Replay attack protection: reject requests older than 5 minutes
    if abs(time.time() - float(ts or 0)) > 300:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Request too old")

    sig_basestring = f"v0:{ts}:{body.decode('utf-8')}"
    expected = "v0=" + hmac.new(
        settings.slack_signing_secret.encode(),
        sig_basestring.encode(),
        hashlib.sha256,
    ).hexdigest()

    if not hmac.compare_digest(expected, signature):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid Slack signature")


# ── Routes ────────────────────────────────────────────────────────────────────


@app.get("/health", response_model=HealthResponse)
def health_check():
    settings = get_settings()
    scheduler = getattr(app.state, "scheduler", None)
    return HealthResponse(
        status="ok",
        database="connected",
        scheduler="running" if scheduler and scheduler.running else "stopped",
    )


@app.post("/slack/events")
async def slack_events(request: Request, db: Session = Depends(get_db)):
    """
    Handle Slack Events API webhooks.

    Supports:
    - url_verification challenge
    - message events
    - reaction_added events
    """
    body = await request.body()

    # Verify Slack signature (skipped in dev if signing secret not set)
    _verify_slack_signature(request, body)

    payload: Dict[str, Any] = json.loads(body)

    # ── URL verification (Slack handshake) ────────────────────────────────────
    if payload.get("type") == "url_verification":
        return {"challenge": payload.get("challenge")}

    event_type = payload.get("event", {}).get("type")

    # ── Message events ────────────────────────────────────────────────────────
    if event_type == "message":
        llm = _get_llm()
        classifier_agent = AttentionClassifierAgent(db, llm_client=llm)
        listener = SlackListenerAgent(db, classifier_agent=classifier_agent)
        listener.handle_message_event(payload)

        # If classified as Jira candidate, evaluate for ticket
        event_data = payload.get("event", {})
        from src.models.schemas import SlackMessageEvent, ClassificationResult
        from src.core.heuristics import HeuristicAnalyser
        from src.models.database import MessageCategory
        heuristics = HeuristicAnalyser(bot_user_id=get_settings().slack_bot_user_id)
        hr = heuristics.analyse(event_data.get("text", ""))
        if hr.category in {MessageCategory.jira_candidate, MessageCategory.escalation}:
            jira_agent = JiraActionAgent(db, llm_client=llm)
            slack_event = SlackMessageEvent(
                ts=event_data.get("ts", ""),
                channel=event_data.get("channel", ""),
                user=event_data.get("user", ""),
                text=event_data.get("text", ""),
                thread_ts=event_data.get("thread_ts"),
            )
            from src.models.schemas import ClassificationResult
            from src.models.database import ProcessingTier
            cr = ClassificationResult(
                category=hr.category,
                confidence=hr.confidence,
                urgency_score=hr.urgency_score,
                ownership_score=hr.ownership_score,
                attention_score=hr.urgency_score,
                processing_tier=ProcessingTier.tier1,
                jira_candidate=(hr.category == MessageCategory.jira_candidate),
            )
            jira_agent.evaluate(slack_event, cr)

    # ── Reaction events ───────────────────────────────────────────────────────
    elif event_type == "reaction_added":
        llm = _get_llm()
        classifier_agent = AttentionClassifierAgent(db, llm_client=llm)
        listener = SlackListenerAgent(db, classifier_agent=classifier_agent)
        listener.handle_reaction_added(payload)

    return Response(status_code=status.HTTP_200_OK)


@app.post("/slack/interactions")
async def slack_interactions(request: Request, db: Session = Depends(get_db)):
    """Handle Slack interactive component payloads (button clicks, etc.)."""
    body = await request.body()
    _verify_slack_signature(request, body)

    form_data = parse_qs(body.decode("utf-8"))
    raw_payload = form_data.get("payload", ["{}"])[0]
    payload = json.loads(raw_payload)

    # Handle Jira approval buttons
    actions = payload.get("actions", [])
    for action in actions:
        action_id = action.get("action_id", "")
        if action_id.startswith("jira_approve_"):
            ticket_id = int(action_id.split("_")[-1])
            jira_agent = JiraActionAgent(db)
            key = jira_agent.approve_ticket(ticket_id)
            if key:
                return {"text": f"✅ Jira ticket {key} created!"}
            return {"text": "⚠️ Jira ticket could not be approved."}
        if action_id.startswith("jira_reject_"):
            ticket_id = int(action_id.split("_")[-1])
            jira_agent = JiraActionAgent(db)
            success = jira_agent.reject_ticket(ticket_id)
            if success:
                return {"text": "🗑️ Jira ticket suggestion dismissed."}
            return {"text": "⚠️ Jira ticket could not be dismissed."}

    return Response(status_code=status.HTTP_200_OK)


@app.get("/api/v1/items", response_model=List[ActionItemResponse])
def list_action_items(db: Session = Depends(get_db)):
    """List all pending action items."""
    repo = ActionItemRepository(db)
    items = repo.get_all_pending(limit=50)
    return items


@app.get("/api/v1/metrics", response_model=List[CostMetricResponse])
def get_cost_metrics(db: Session = Depends(get_db)):
    """Get AI cost metrics for today."""
    repo = AICostMetricRepository(db)
    return repo.get_today_summary()


@app.post("/api/v1/summary/trigger")
def trigger_summary(db: Session = Depends(get_db)):
    """Manually trigger the daily summary (admin endpoint)."""
    settings = get_settings()
    slack = SlackClient()
    llm = LLMClient() if settings.openai_api_key else None
    agent = DailySummaryAgent(db, slack_client=slack, llm_client=llm)
    success = agent.run()
    return {"success": success}


@app.post("/api/v1/jira/{ticket_id}/approve")
def approve_jira_ticket(ticket_id: int, db: Session = Depends(get_db)):
    """Approve a pending Jira ticket (admin endpoint)."""
    agent = JiraActionAgent(db)
    key = agent.approve_ticket(ticket_id)
    if not key:
        raise HTTPException(status_code=404, detail="Ticket not found or not approvable")
    return {"jira_issue_key": key}
