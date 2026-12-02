# LabPilot: AI Workshop Planner & Tool-Integration Hub

LabPilot is a full-stack prototype for an AI lab that runs many workshops and wants its tools to
talk to each other. Organizers describe a workshop in plain language, an AI agent finds a slot
that works for everyone, books a suitable room, drafts an agenda and pushes the invite to the
calendar (Microsoft Graph). Admins manage identities and roles, and every data flow to external
tools is logged.

> Personal portfolio project, built in December 2026 as a job-specific prototype.

---

## Problem statement

Workshop planning in a research or innovation lab is mostly manual: checking people's calendars,
finding a room with the right equipment, writing an agenda, sending invites and keeping several
tools in sync. This takes time, causes double bookings and leaves no trace of which system was
updated when.

## Objectives

1. Turn a natural-language request ("2 hour hackathon with Anna and Jonas next week, projector
   needed") into a booked workshop with an agenda in one step.
2. Offer the same capabilities through a clean REST API and a web UI.
3. Provide identity and role management for the lab.
4. Keep external tools (calendar, chat webhooks) in sync and make every data flow auditable.
5. Be easy to run locally and straightforward to deploy with Docker and CI/CD (AWS-ready).

## Main features

| Area | What is implemented |
|---|---|
| **AI planning agent** | Tool-calling agent (`find_people`, `list_rooms`, `find_slots`, `create_workshop`, `book_workshop`, `list_workshops`). Runs on any OpenAI-compatible LLM; without an API key a deterministic offline planner parses intent (duration, date window, participants, equipment, title) so the feature always works. Automatic fallback to offline mode if the LLM call fails. |
| **Intelligent scheduling** | Constraint-based slot finder: working days and hours, participants' busy times, existing workshops, room capacity and equipment, no past slots. Transparent scoring (earlier date, morning focus, room fit, buffer time) with human-readable reasons. |
| **Agenda generation** | Template engine that recognises workshop types (hackathon, ideation, training, retrospective), adds breaks for long sessions and always sums to the exact duration. Optional LLM refinement with strict JSON validation and fallback. |
| **Identity management** | Registration, bcrypt password hashing, JWT access tokens, role-based access (`admin`, `organizer`, `member`), account deactivation, admin self-lockout protection, optional bootstrap admin. |
| **REST API** | FastAPI with OpenAPI docs at `/docs`, Pydantic validation, consistent error codes (400/401/403/404/409/422). |
| **Microsoft Graph integration** | Calendar events are created, updated and deleted via Graph (`/users/{id}/events`), free/busy is imported via `calendar/getSchedule`. Client-credentials OAuth2 with token caching. A mock mode allows development without a tenant. |
| **Data flows & audit** | Webhook notifications (Teams/Slack style JSON), sync log of every connector call with status and detail, visible in the UI. |
| **Web UI** | Responsive single-page app (vanilla JS, no build step): workshops dashboard, planner with ranked suggestions, agent chat with visible tool steps, integrations page with health and logs. |
| **Persistence** | SQLAlchemy 2 models; SQLite for local use, PostgreSQL in Docker Compose / cloud. |
| **DevOps** | Dockerfile (non-root user, health check), docker-compose with PostgreSQL, GitHub Actions (ruff lint, pytest, image build + container smoke test), AWS deployment guide. |

## Technology stack

- **Backend:** Python 3.11+, FastAPI, Pydantic v2, SQLAlchemy 2, Uvicorn
- **Identity:** PyJWT, bcrypt, OAuth2 password flow
- **AI:** OpenAI-compatible Chat Completions with tool calling (via `httpx`, no vendor SDK lock-in)
- **Integrations:** Microsoft Graph REST API (calendar, free/busy), outgoing webhooks
- **Database:** SQLite (dev), PostgreSQL 16 (Docker / AWS RDS)
- **Frontend:** HTML, CSS, vanilla JavaScript
- **Quality & delivery:** pytest, ruff, Docker, Docker Compose, GitHub Actions, AWS App Runner / ECS guide

## Architecture

```
 Browser (SPA)  ──HTTP/JSON──►  FastAPI routers  ──►  Services  ──►  SQLAlchemy ──► SQLite / PostgreSQL
                                 auth, users          scheduler
                                 rooms, busy          agenda ──────► LLM (OpenAI-compatible, optional)
                                 workshops            agent (tool calling)
                                 planner              workshops (use cases)
                                 agent                sync ────────► Microsoft Graph (calendar, free/busy)
                                 integrations                 └────► Webhook (Teams / Slack)
```

The REST API and the agent share the same service layer (`app/services/workshops.py`), so
business rules (permissions, conflict checks, calendar sync) are enforced once.

### Folder structure

```
labpilot/
├── app/
│   ├── main.py              # FastAPI app, startup, health, static UI
│   ├── config.py            # settings from environment / .env
│   ├── database.py          # engine + session
│   ├── models.py            # User, Room, BusySlot, Workshop, Participant, SyncLog
│   ├── schemas.py           # request/response validation
│   ├── security.py          # hashing, JWT, role checks
│   ├── routers/             # auth/users, rooms, workshops/planner, agent, integrations
│   ├── services/
│   │   ├── scheduler.py     # constraint-based slot search and ranking
│   │   ├── agenda.py        # agenda templates + LLM refinement
│   │   ├── agent.py         # planning agent (LLM tool calling + offline mode)
│   │   ├── llm.py           # OpenAI-compatible client
│   │   ├── graph.py         # Microsoft Graph connector (live + mock)
│   │   ├── sync.py          # calendar push, webhook, availability import, audit log
│   │   └── workshops.py     # shared use cases
│   └── static/              # index.html, app.js, styles.css
├── scripts/seed.py          # demo users and rooms
├── tests/                   # 29 pytest tests
├── docs/aws-deployment.md
├── Dockerfile, docker-compose.yml
├── .github/workflows/ci.yml
├── requirements.txt, requirements-dev.txt, ruff.toml, pytest.ini
└── .env.example
```

## Installation

Requirements: Python 3.11 or newer (tested with 3.12/3.13), or Docker.

```bash
cd labpilot
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
cp .env.example .env               # Windows: copy .env.example .env
```

## Configuration

All settings are environment variables (see `.env.example`):

| Variable | Purpose | Default |
|---|---|---|
| `DATABASE_URL` | SQLAlchemy URL | `sqlite:///./labpilot.db` |
| `JWT_SECRET` | signing key for access tokens (**set a long random value**) | dev placeholder |
| `LLM_PROVIDER` | `offline` or `openai` | `offline` |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_MODEL` | any OpenAI-compatible endpoint | – |
| `GRAPH_MODE` | `mock` or `live` | `mock` |
| `GRAPH_TENANT_ID`, `GRAPH_CLIENT_ID`, `GRAPH_CLIENT_SECRET`, `GRAPH_CALENDAR_USER` | Entra ID app registration with `Calendars.ReadWrite` application permission | – |
| `NOTIFICATION_WEBHOOK_URL` | incoming webhook for workshop events | – |
| `BOOTSTRAP_ADMIN_EMAIL`, `BOOTSTRAP_ADMIN_PASSWORD` | admin created on first start | – |

No credentials are included in this repository.

## Running the application

**Locally**

```bash
python -m scripts.seed               # optional demo data
uvicorn app.main:app --reload
```

Open http://localhost:8000 (UI) or http://localhost:8000/docs (API).

**With Docker Compose (API + PostgreSQL)**

```bash
cp .env.example .env                 # set JWT_SECRET and POSTGRES_PASSWORD
docker compose up --build
docker compose exec api python -m scripts.seed
```

Demo accounts created by the seed script (password `labpilot-demo`, demo only):
`admin@labpilot.example.com`, `organizer@labpilot.example.com`, `anna@…`, `jonas@…`, `mia@…`.

## Usage examples

**Agent (UI → "AI Agent" tab, or API):**

```text
Plan a 2 hour workshop on "GenAI prototyping sprint" with Anna and Jonas next week, we need a projector
→ Booked 'GenAI prototyping sprint' (#1) on 2026-12-07 12:00 in GPU Lab for 120 minutes with
  2 participant(s) plus you. The agenda has 5 items and a calendar invite was created.
  Tools used: find_slots → create_workshop → book_workshop
```

(Anna is busy on Monday morning in the demo data, so the agent picks the first slot after that.)

**REST API:**

```bash
TOKEN=$(curl -s -X POST localhost:8000/api/auth/token \
  -d "username=organizer@labpilot.example.com&password=labpilot-demo" | python -c "import sys,json;print(json.load(sys.stdin)['access_token'])")

# create a draft workshop (agenda is generated)
curl -X POST localhost:8000/api/workshops -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"title":"RAG onboarding","goal":"Introduction to retrieval-augmented generation","duration_minutes":90,"participant_ids":[3,5]}'

# ranked slot suggestions
curl "localhost:8000/api/workshops/1/suggestions?earliest=2026-12-07&latest=2026-12-11" -H "Authorization: Bearer $TOKEN"

# book a slot (creates the calendar event and logs the data flow)
curl -X POST localhost:8000/api/workshops/1/schedule -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"start":"2026-12-07T09:00:00","room_id":1}'

# agent
curl -X POST localhost:8000/api/agent/chat -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"message":"show my workshops"}'
```

## Testing

```bash
ruff check .
pytest
```

The 29 tests cover identity (registration, login, invalid tokens, role checks, deactivation),
the scheduler (busy times, working hours, weekends, past slots, capacity/equipment, ranking),
the workshop lifecycle (create → suggest → book → conflict → cancel, with calendar sync and audit
log), the agent in offline mode, the LLM tool-calling loop against a mocked OpenAI-compatible API,
LLM failure fallback, the live Graph connector against mocked Graph endpoints (token caching,
event creation, free/busy parsing), availability import and webhooks.

Verified during development: all tests pass, ruff is clean, the UI flow works end to end in a
headless browser, and the Docker image builds and runs with docker-compose on PostgreSQL 16.

### Known limitations

- The live LLM and live Microsoft Graph modes are tested against mocked HTTP endpoints, not a real
  OpenAI account or Microsoft 365 tenant.
- Times are stored as lab-local wall-clock times (single time zone).
- Schema changes use `create_all`; a production setup would add Alembic migrations.

## Future improvements

- Microsoft Entra ID (OIDC) single sign-on and group-to-role mapping.
- Alembic migrations and a background worker for sync retries.
- Graph change notifications (webhooks) instead of on-demand availability import.
- Agent memory across conversations and RAG over past workshop notes.
- Terraform/CDK for the AWS setup described in `docs/aws-deployment.md`.

## How this project matches the Siemens AI Lab role

| Job description | Where it shows up in LabPilot |
|---|---|
| Intelligent workshop planning and AI agents for future collaboration | Scheduler + agenda engine + tool-calling planning agent |
| Features across the stack: backend, frontend, data models, API integration | FastAPI backend, SPA frontend, SQLAlchemy data model, LLM and Graph integrations |
| Selecting deployment strategies | Docker, docker-compose, CI pipeline, AWS App Runner vs. ECS guide |
| Identity management, API connections, seamless data flows between tools | JWT/RBAC identity layer, Graph calendar sync, webhooks, sync audit log |
| Git, REST APIs, databases, AI architectures | REST API with OpenAPI, PostgreSQL/SQLite, agent architecture with offline fallback |
| Docker, CI/CD, cloud deployment (AWS), Microsoft Graph API | Dockerfile, GitHub Actions, AWS guide, Graph connector |
| Full lifecycle from concept to deployment | Requirements → design → implementation → tests → containerised deployment |
