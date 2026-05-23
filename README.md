# Slack Attention Guardian

A lightweight, cost-efficient autonomous AI agent that acts as a proactive **Attention Guardian** for Slack conversations — reducing missed action items, forgotten follow-ups, and silent communication gaps for engineering leaders, managers, and ICs.

> Behaves like an engineering chief-of-staff: smart, calm, and never spammy.

---

## Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                         FastAPI Application                         │
│  POST /slack/events  │  GET /health  │  GET /api/v1/*              │
└────────────────────────────┬────────────────────────────────────────┘
                             │ Slack Events API
              ┌──────────────▼──────────────┐
              │      Slack Listener Agent    │  (idempotent, deduped)
              └──────────────┬──────────────┘
                             │
              ┌──────────────▼──────────────┐
              │  Attention Classifier Agent  │
              │                             │
              │  ┌──────────────────────┐   │
              │  │  Tier 1: Heuristics  │   │  regex + keyword (FREE)
              │  │  (80–95% of msgs)    │   │  confidence >= 0.80 → done
              │  └──────────┬───────────┘   │
              │             │ low confidence │
              │  ┌──────────▼───────────┐   │
              │  │  Tier 2: gpt-4o-mini │   │  ~$0.00015/1K tokens
              │  │  (medium cases)      │   │  confidence >= 0.65 → done
              │  └──────────┬───────────┘   │
              │             │ still low      │
              │  ┌──────────▼───────────┐   │
              │  │  Tier 3: gpt-4o      │   │  premium — high-value only
              │  │  (ambiguous/complex) │   │
              │  └──────────────────────┘   │
              └──────────────┬──────────────┘
                             │
        ┌────────────────────┼────────────────────┐
        │                    │                    │
┌───────▼──────┐  ┌──────────▼──────┐  ┌────────▼───────┐
│ Memory Agent │  │ Reminder Agent  │  │  Jira Agent    │
│ (thread ctx) │  │ (grouped, calm) │  │ (auto/approval)│
└──────────────┘  └─────────────────┘  └────────────────┘
                             │
              ┌──────────────▼──────────────┐
              │    Daily Summary Agent       │  runs at 8:30am
              │    (executive digest)        │
              └─────────────────────────────┘
```

### Multi-Tier Intelligence Pipeline

| Tier | Technology | Cost | When Used |
|------|-----------|------|-----------|
| **Tier 1** | Regex + keyword heuristics | FREE | 80-95% of messages |
| **Tier 2** | `gpt-4o-mini` | ~$0.00015/1K input tokens | Medium-confidence cases |
| **Tier 3** | `gpt-4o` | ~$0.005/1K input tokens | Ambiguous/escalation/summaries |

### Message Categories

| Category | Description | Priority |
|----------|-------------|----------|
| `escalation` | Incidents, outages, production issues | Critical |
| `blocker` | Blocked work, stuck items | High |
| `action_required` | PR reviews, approvals, direct asks | High |
| `awaiting_response` | Unanswered questions, follow-ups | Medium |
| `jira_candidate` | Tasks that should be tracked in Jira | Medium |
| `meeting_followup` | Action items from meetings | Medium |
| `informational` | FYI messages, no action needed | Low |
| `low_priority` | General chat, announcements | Minimal |

---

## Features

- **Attention Detection** — Classifies messages using a 3-tier pipeline (heuristics → lightweight AI → premium AI)
- **Attention Drift Detection** — Detects when action items fall out of attention and sends intelligent reminders
- **Daily Executive Summary** — Generates a morning digest of unresolved items, action items, PRs, and Jira candidates
- **Jira Integration** — Suggests or auto-creates Jira tickets from Slack conversations (configurable mode)
- **Memory & Context** — Maintains compressed thread contexts to avoid re-sending full history to LLMs
- **Cost Efficiency** — Tracks AI call volume, tokens, and estimated USD cost daily
- **Smart Reminders** — Groups related items, routes them to assignees, respects work hours/timezones, applies backoff to avoid spam
- **Security** — Slack signature verification, least-privilege, encrypted secrets via environment variables

---

## Quickstart

### Prerequisites

- Python 3.11+
- A Slack App with the [Events API](https://api.slack.com/events-api) enabled
- (Optional) OpenAI API key for AI classification
- (Optional) Jira Cloud credentials

### 1. Clone and configure

```bash
git clone https://github.com/vialyx/slack-attention-guardian.git
cd slack-attention-guardian
cp .env.example .env
# Edit .env with your credentials
```

### 2. Install dependencies

```bash
pip install -r requirements.txt
```

### 3. Run the server

```bash
uvicorn src.main:app --reload --port 8000
```

### 4. Expose to Slack (development)

Use [ngrok](https://ngrok.com/) or similar to expose your local server:

```bash
ngrok http 8000
```

Set your Slack App's **Event Subscriptions Request URL** to:
```
https://your-ngrok-url.ngrok.io/slack/events
```

### 5. Subscribe to Slack events

In your Slack App settings, subscribe to these **Bot Events**:
- `message.channels`
- `message.groups`
- `message.im`
- `reaction_added`
- `app_mention`

---

## Docker Deployment

```bash
# Build and start
docker-compose up -d

# View logs
docker-compose logs -f guardian

# Stop
docker-compose down
```

The container persists data in a named Docker volume (`guardian_data`).

---

## Configuration

All configuration is via environment variables. See [`.env.example`](.env.example) for the full list.

| Variable | Description | Default |
|----------|-------------|---------|
| `SLACK_BOT_TOKEN` | Bot OAuth token (`xoxb-...`) | required |
| `SLACK_SIGNING_SECRET` | For webhook signature verification | required |
| `OPENAI_API_KEY` | OpenAI key (optional — disables AI tiers if absent) | optional |
| `JIRA_BASE_URL` | e.g. `https://your-org.atlassian.net` | optional |
| `JIRA_MODE` | `approval` (send Slack approval buttons) or `auto` (create immediately) | `approval` |
| `DATABASE_URL` | SQLite or PostgreSQL URL | `sqlite:///./data/guardian.db` |
| `USER_TIMEZONE` | Your local timezone (e.g. `America/New_York`) | `UTC` |
| `WORK_HOURS_START` | Start of work hours (0-23) | `9` |
| `WORK_HOURS_END` | End of work hours (0-23) | `18` |
| `DAILY_SUMMARY_TARGET_USER_ID` | Slack user ID to receive daily digest | required |
| `DAILY_SUMMARY_HOUR` | Hour to send daily summary (local time) | `8` |
| `SLA_URGENT_MINUTES` | SLA for urgent items before first reminder | `15` |
| `SLA_NORMAL_MINUTES` | SLA for normal items | `60` |
| `TIER1_CONFIDENCE_THRESHOLD` | Min confidence to skip AI tiers | `0.80` |
| `TIER2_CONFIDENCE_THRESHOLD` | Min confidence to skip Tier 3 | `0.65` |

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/slack/events` | Slack Events API webhook |
| `POST` | `/slack/interactions` | Slack interactive components |
| `GET` | `/health` | Health check |
| `GET` | `/api/v1/items` | List pending action items |
| `GET` | `/api/v1/metrics` | AI cost metrics for today |
| `POST` | `/api/v1/summary/trigger` | Trigger daily summary manually |
| `POST` | `/api/v1/jira/{id}/approve` | Approve a pending Jira ticket |

---

## Database Schema

The system uses SQLAlchemy ORM with SQLite (default) or PostgreSQL.

| Table | Purpose |
|-------|---------|
| `messages` | Raw Slack messages with classification results |
| `action_items` | Extracted action items with SLA tracking |
| `reminders` | Sent/pending reminder log |
| `daily_summaries` | Generated daily digest records |
| `jira_tickets` | Suggested/created Jira tickets |
| `user_preferences` | Per-user settings and learned behaviour |
| `ai_cost_metrics` | Daily AI call counts and cost tracking |

---

## Project Structure

```
slack-attention-guardian/
├── src/
│   ├── main.py                    # FastAPI app & Slack webhook handler
│   ├── config.py                  # Pydantic Settings configuration
│   ├── agents/
│   │   ├── slack_listener.py      # Slack event ingestion & deduplication
│   │   ├── attention_classifier.py # Classification pipeline orchestrator
│   │   ├── memory_context.py      # Thread context compression & memory
│   │   ├── reminder.py            # Intelligent reminder orchestration
│   │   ├── daily_summary.py       # Daily executive digest generator
│   │   └── jira_action.py         # Jira ticket suggestion & creation
│   ├── core/
│   │   ├── heuristics.py          # Tier 1: regex/keyword classifier
│   │   ├── classifier.py          # Multi-tier pipeline orchestration
│   │   └── scoring.py             # Attention score computation model
│   ├── integrations/
│   │   ├── slack_client.py        # Slack SDK wrapper
│   │   ├── jira_client.py         # Jira Cloud REST API client
│   │   └── llm_client.py          # OpenAI client (Tier 2/3) + cost tracking
│   ├── models/
│   │   ├── database.py            # SQLAlchemy models + engine setup
│   │   └── schemas.py             # Pydantic schemas (DTOs)
│   ├── repositories/
│   │   ├── message_repo.py        # Message data access layer
│   │   ├── action_item_repo.py    # Action item data access layer
│   │   └── support_repos.py       # Reminder, Jira, metrics repositories
│   └── utils/
│       ├── logging.py             # Structured logging setup
│       └── timezone.py            # Work-hours and timezone utilities
├── tests/
│   ├── test_heuristics.py         # Tier 1 classifier tests (43 cases)
│   ├── test_scoring.py            # Attention scoring model tests
│   ├── test_classifier.py         # Multi-tier pipeline tests
│   ├── test_database.py           # Database engine setup tests
│   ├── test_jira_action.py        # Jira approval flow helper tests
│   ├── test_reminder.py           # Reminder recipient routing tests
│   └── test_timezone.py           # Work-hours utility tests
├── Dockerfile
├── docker-compose.yml
├── requirements.txt
└── .env.example
```

---

## Running Tests

```bash
pytest tests/ -v
# 66 tests, all passing
```

---

## Cost Efficiency Design

The system is built to be **extremely cheap to operate**:

1. **80-95% of messages** are handled by Tier 1 (zero API cost)
2. **Tier 2** (gpt-4o-mini) costs ~$0.00015/1K input tokens — a typical message costs < $0.0001
3. **Tier 3** (gpt-4o) is only invoked for escalations, summaries, and Jira drafts
4. **Context compression** prevents repeatedly sending full Slack history to LLMs
5. **Batched daily summaries** instead of per-message API calls
6. **AI calls avoided** metric is tracked daily

Estimated cost for an individual engineer: **< $0.10/day** in typical usage.

---

## Production Hardening

For production deployment:

1. **Switch to PostgreSQL**: Set `DATABASE_URL=postgresql://user:pass@host/db`
2. **Enable Redis** (optional): Set `REDIS_URL=redis://localhost:6379` for distributed queue support
3. **Set `SLACK_SIGNING_SECRET`**: Enables Slack webhook signature verification
4. **Use Docker secrets** or a vault for credential management
5. **Enable HTTPS**: Place the container behind an HTTPS reverse proxy (nginx/caddy)
6. **Monitor metrics**: Poll `GET /api/v1/metrics` to track AI costs
7. **Set `APP_ENV=production`**: Disables SQLAlchemy query echo logging

---

## MVP Roadmap

- [x] Multi-tier attention classification engine
- [x] Slack Events API integration
- [x] Action item tracking with SLA-based reminders
- [x] Daily executive summary generation
- [x] Jira ticket suggestion and creation
- [x] Memory/context compression
- [x] AI cost tracking and observability
- [x] Docker deployment
- [ ] GitHub/GitLab PR review summarization
- [ ] Calendar integration for meeting follow-ups
- [ ] Multi-user org-wide mode
- [ ] RAG-based long-term memory layer
- [ ] Voice summary generation
- [ ] Team burnout/risk indicators

---

## License

MIT — see [LICENSE](LICENSE).
