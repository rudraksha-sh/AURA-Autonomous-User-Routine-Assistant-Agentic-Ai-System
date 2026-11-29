# ✨ AURA — Autonomous User Routine Assistant

<p align="center">
  <img src="https://readme-typing-svg.demolab.com?font=Fira+Code&weight=600&size=25&duration=3000&pause=800&color=8B5CF6&center=true&vCenter=true&width=850&lines=Turn+your+goals+into+actionable+plans.;Plan+smarter.+Execute+better.;Your+AI-powered+routine+assistant." alt="Animated AURA introduction" />
</p>

<p align="center">
  <strong>An AI-assisted goal planning and routine management platform.</strong>
  <br />
  Transform ambitions into structured plans, actionable tasks, and measurable progress.
</p>

> **Development release scope:** Tasks 27–32 add bounded local tool execution, local-model planning, durable approvals, verification and an execution dashboard. The local development workflow uses free software. Google writes remain disabled by default and were validated with mocks only. Existing hosted links below are not evidence of a Task 32 production release.

<p align="center">
  <a href="https://aura-autonomous-user-routine-assist.vercel.app">
    <img src="https://img.shields.io/badge/🌐_Live_Demo-Visit_AURA-8B5CF6?style=for-the-badge" alt="Visit live demo" />
  </a>
  <a href="https://github.com/rudraksha-sh/AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System">
    <img src="https://img.shields.io/badge/GitHub-Repository-181717?style=for-the-badge&logo=github" alt="GitHub repository" />
  </a>
  <a href="https://aura-backend-cz7k.onrender.com/docs">
    <img src="https://img.shields.io/badge/API-Documentation-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="API documentation" />
  </a>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/Frontend-Next.js-black?style=flat-square&logo=next.js" alt="Next.js" />
  <img src="https://img.shields.io/badge/Backend-FastAPI-009688?style=flat-square&logo=fastapi" alt="FastAPI" />
  <img src="https://img.shields.io/badge/Language-Python-3776AB?style=flat-square&logo=python&logoColor=white" alt="Python" />
  <img src="https://img.shields.io/badge/Language-TypeScript-3178C6?style=flat-square&logo=typescript&logoColor=white" alt="TypeScript" />
  <img src="https://img.shields.io/badge/Database-PostgreSQL-4169E1?style=flat-square&logo=postgresql&logoColor=white" alt="PostgreSQL" />
  <img src="https://img.shields.io/badge/AI-OpenRouter-8B5CF6?style=flat-square" alt="OpenRouter" />
  <img src="https://img.shields.io/badge/Deployment-Vercel-black?style=flat-square&logo=vercel" alt="Vercel" />
  <img src="https://img.shields.io/badge/Deployment-Render-46E3B7?style=flat-square&logo=render&logoColor=black" alt="Render" />
</p>

---

## 🌌 Overview

**AURA (Autonomous User Routine Assistant)** is an AI-assisted productivity platform designed to bridge the gap between setting a goal and consistently executing the work required to achieve it.

Instead of leaving users with a simple checklist, AURA aims to transform goals into structured plans, organize tasks, and support progress tracking through an integrated web application.

The platform combines a modern web interface, a Python API, persistent data storage, AI-assisted planning, and a deterministic fallback planner.

### 🎯 The problem

People often struggle to translate ambitious goals into realistic daily actions. Generic task managers store tasks, but they do not necessarily help users determine what to do next.

### 💡 The AURA approach

- **Define:** Capture a goal and its relevant constraints.
- **Decompose:** Generate a structured, actionable plan.
- **Organize:** Represent planned work as persistent tasks.
- **Execute:** Manage tasks and update progress.
- **Improve:** Expand toward adaptive scheduling, personalized recommendations, and agentic workflows.

## Agent workflows

Open **Planner → Agent workflows** to preview and approve a goal plan, estimate a schedule, simulate a shorter workday or compare a revised plan. Local task creation requires individual approval or an explicitly selected goal-scoped grant. The workspace shows verification receipts and supports undo for unchanged task batches.

- [Architecture audit](docs/ARCHITECTURE_AUDIT.md) and [architecture and API](docs/ARCHITECTURE.md)
- [Agent catalog](docs/AGENT_CATALOG.md), [permissions](docs/PERMISSIONS.md), and [rollback](docs/ROLLBACK.md)
- [Setup and deployment](docs/SETUP.md), [test report](docs/TEST_REPORT.md), and [cleanup report](docs/CLEANUP_REPORT.md)

## Unified goal lifecycle and autonomous execution (local development)

AURA's **Create a goal** form is the primary entry point. Select **Automatically plan, schedule and execute this goal** to persist one goal-linked planning workflow. The background worker passes it through the existing LangGraph, previews and validates a tool plan, and waits for approval. After approval, AURA creates the associated tasks and schedule, dispatches authorized and due actions through the durable outbox, independently verifies results and synchronizes task/goal progress. The model cannot grant permissions or dispatch tools directly. Human tasks remain pending until the user completes them.

The goal detail page now shows its task breakdown and linked workflow, approvals, progress, dependencies and verified artifacts. The global Execution dashboard at **Planner → Execution** remains available for cross-workflow monitoring, audit and advanced controls. Both use authenticated polling. Local workspaces and sandboxed runtimes are configured separately. Google Calendar/Gmail/Drive write operations require incremental consent and individual approval and are disabled by default. See [Unified goal lifecycle](docs/GOAL_LIFECYCLE.md).

First-run Windows PowerShell setup (Docker Desktop, Python, Node.js and Ollama required):

```powershell
.\scripts\dev.ps1 -Setup -DatabasePort 15433 -OllamaUrl http://127.0.0.1:11435
# Later starts can omit -Setup; the selected port/model endpoint are configurable.
.\scripts\dev.ps1 -DatabasePort 15433 -OllamaUrl http://127.0.0.1:11435
# Open http://127.0.0.1:3000/goals and create a goal
.\scripts\dev.ps1 -Stop
```

The script uses a distinct launcher-owned pgvector database on loopback port `15433` by default (override with `-DatabasePort`), applies local migrations only after an authenticated SQL identity check, starts API/worker/frontend with health checks, and refuses occupied or foreign resources. `-OllamaUrl` selects an already-running loopback Ollama endpoint. It never uses port `5433` and leaves other disposable databases untouched. The port, container project and named volume are isolated from the separate test database on `15432`. See the [local demo/viva guide](docs/DEMO_GUIDE.md), [capability matrix](docs/CAPABILITY_MATRIX.md), [execution tools](docs/EXECUTION_TOOLS.md), [Google execution](docs/GOOGLE_EXECUTION.md), [tool orchestration](docs/TOOL_ORCHESTRATION.md), [local AI](docs/LOCAL_AI.md), and [execution dashboard](docs/EXECUTION_DASHBOARD.md).

```mermaid
flowchart LR
  User[Goal and constraints] --> Sup[Supervisor]
  Sup --> Ctx[Context and Memory]
  Ctx --> Plan[Planner: Ollama or deterministic fallback]
  Plan --> Validate[Typed tool, ownership, budget and permission validation]
  Validate --> Review[Plan preview and approval]
  Review --> Graph[Existing persisted LangGraph workflow]
  Graph --> Outbox[Durable action outbox]
  Outbox --> Worker[Background worker]
  Worker --> Tools[Registered local or approved provider tools]
  Tools --> Verify[Independent Verification Agent]
  Verify --> Artifact[Verified artifact and audit shown in dashboard]
  Verify -->|bounded recovery| Plan
```

This is a development release, not a production-readiness declaration. Current regression evidence and remaining gaps are recorded in [TEST_REPORT.md](docs/TEST_REPORT.md) and [RELEASE_READINESS.md](docs/RELEASE_READINESS.md).

## 🚀 Live Application

| Component | Link |
|---|---|
| 🌐 Frontend application | [Launch AURA](https://aura-autonomous-user-routine-assist.vercel.app) |
| ⚙️ Backend API | [AURA Backend](https://aura-backend-cz7k.onrender.com) |
| 📚 API documentation | [Swagger UI](https://aura-backend-cz7k.onrender.com/docs) |
| 💻 Source code | [GitHub Repository](https://github.com/rudraksha-sh/AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System) |

*Deployment availability and API documentation depend on the current hosting configuration. The backend may take time to wake up after inactivity.*

## ✨ Features

### 🔐 Authentication and account security

- User registration and email verification.
- Password-based authentication.
- JWT-based API authentication.
- Email OTP workflows for supported account-security operations.
- Optional two-factor authentication workflows.

### 🎯 Goal management

- Create and manage goals.
- Store goal descriptions, priorities, and deadlines.
- Optionally start the complete lifecycle from goal creation: plan, review, schedule, execute authorized actions, verify outcomes, and synchronize task progress.
- Keep human-required tasks actionable and pending until the user marks them complete.
- View linked tasks, workflow dependencies, approvals, execution progress, and verified artifacts on the goal detail page.
- Maintain persistent goal, task, schedule, workflow, and verification records.

### 🧠 AI-assisted planning

- Generate proposed plans from natural-language goals.
- Structure plans into individual tasks.
- Capture task descriptions, priorities, estimated duration, and ordering.
- Use OpenRouter when AI planning is configured.
- Fall back to deterministic rule-based planning when appropriate.
- Preview and save plans through supported API workflows.

### 📋 Task management

- Persist task status and priority.
- Track estimated duration and task ordering.
- Support optional task deadlines.
- Associate tasks with their goals.
- Use idempotency keys in supported plan-saving workflows to reduce duplicate writes during retries.

### 🔗 Google integration

- Google OAuth authorization flow.
- Persisted integration status.
- Support for configured Google account identity and Gmail, Calendar, and Drive scopes, subject to consent and implementation availability.

### 🛠️ Developer experience

- FastAPI-generated OpenAPI documentation.
- SQLAlchemy database models.
- Alembic database migrations.
- Pytest unit and integration test suites.
- Docker Compose configuration for local PostgreSQL.

> **Implementation note:** Feature availability can differ between local and deployed versions. Planned capabilities below are roadmap items, not claims that those capabilities are already implemented.

## 🏗️ System Architecture

```mermaid
flowchart TD
    U["👤 User"] --> FE["Next.js Frontend"]
    FE -->|"HTTPS / JSON"| API["FastAPI Backend"]

    API --> AUTH["Authentication & Security"]
    API --> GOALS["Goal & Task Services"]
    API --> PLANNER["Planning Service"]

    AUTH --> DB[("PostgreSQL")]
    GOALS --> DB
    PLANNER --> AI["OpenRouter AI Provider"]
    PLANNER --> RULES["Rule-Based Fallback"]
    PLANNER --> DB

    API --> GOOGLE["Google OAuth Integration"]

    FE -. "Hosted on Vercel" .-> HOST1["Frontend Deployment"]
    API -. "Hosted on Render" .-> HOST2["Backend Deployment"]
    DB -. "Hosted database" .-> HOST3["Neon PostgreSQL"]
```

### Request lifecycle

1. A user submits a goal through the frontend.
2. The frontend sends a request to the FastAPI backend.
3. The backend validates the request and applies the relevant business rules.
4. The planning service uses the configured AI provider or deterministic fallback.
5. The generated plan is returned for preview and can be saved through supported workflows.
6. Persisted goals and tasks can be retrieved for subsequent interactions.

## 🧰 Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | Next.js, React, TypeScript |
| API | Python, FastAPI |
| Validation | Pydantic |
| ORM | SQLAlchemy |
| Migrations | Alembic |
| Database | PostgreSQL, SQLite for selected tests |
| AI integration | OpenRouter |
| Authentication | JWT, email verification, OTP workflows |
| External integration | Google OAuth |
| Frontend hosting | Vercel |
| Backend hosting | Render |
| Hosted database | Neon PostgreSQL |
| Testing | Pytest |
| Local database infrastructure | Docker Compose |

## 📂 Repository Structure

```text
AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System/
│
├── backend/
│   ├── app/
│   │   ├── agents/          # Agent and planner service logic
│   │   ├── api/routes/      # FastAPI route handlers
│   │   ├── core/            # Configuration and security
│   │   ├── integrations/    # External service integrations
│   │   ├── models/          # SQLAlchemy models
│   │   ├── schemas/         # Request and response schemas
│   │   └── services/        # Application business logic
│   │
│   ├── alembic/             # Database migrations
│   ├── scripts/             # Development utilities
│   ├── tests/               # API/integration tests
│   ├── unit_tests/          # Unit and isolated workflow tests
│   ├── docker-compose.yml   # Local PostgreSQL service
│   └── requirements.txt
│
├── frontend/
│   ├── app/                 # Next.js routes and pages
│   └── services/            # API service clients
│
├── .gitignore
└── README.md
```

*Directory contents may evolve as development continues.*

## ⚙️ Getting Started

### Prerequisites

Install the following tools:

- Git
- Python compatible with the backend dependencies
- Node.js and npm compatible with the frontend
- Docker Desktop with Docker Compose, or a separately configured PostgreSQL instance
- Optional OpenRouter API key for live AI planning
- Optional Google OAuth credentials for live Google connections

### 1. Clone the repository

```bash
git clone https://github.com/rudraksha-sh/AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System.git

cd AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System
```

### 2. Start PostgreSQL

Open Docker Desktop and wait for the Docker Engine to become available.

From the backend directory, run:

```powershell
cd backend
docker compose up -d postgres
docker ps
```

The current Compose configuration maps host port `5433` to PostgreSQL's container port `5432`.

Compose defines the local development database `aura_db`. Tests use isolated SQLite by default. See the setup guide for optional PostgreSQL testing in a disposable loopback database.

**Important:** Never point test cleanup fixtures at a production or personal development database.

### 3. Configure the backend

From `backend/`, create and activate a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1

python -m pip install --upgrade pip
pip install -r requirements.txt
```

Create a local `.env` file using the repository's environment example, if available.

Configure the variables required by `backend/app/core/config.py`. These include:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Database connection URL |
| `JWT_SECRET_KEY` | JWT signing secret |
| `OPENROUTER_API_KEY` | AI provider API key |
| `AI_PROVIDER` | Configured AI provider |
| `CORS_ORIGINS` | Permitted frontend origins |
| `GOOGLE_CLIENT_ID` | Google OAuth client ID |
| `GOOGLE_CLIENT_SECRET` | Google OAuth client secret |
| `GOOGLE_REDIRECT_URI` | Google OAuth callback URL |

Email and OTP settings may also be required. Refer to the backend configuration and environment example for exact names and defaults.

Never commit `.env` files, API keys, database passwords, or OAuth secrets.

Apply database migrations:

```powershell
alembic upgrade head
```

Start the backend:

```powershell
uvicorn app.main:app --reload
```

Typical local URLs:

- API: `http://127.0.0.1:8000`
- Swagger UI: `http://127.0.0.1:8000/docs`

Swagger UI is available only when enabled by the application configuration.

### 4. Configure the frontend

Open a second terminal at the repository root:

```powershell
cd frontend
npm ci
```

Configure the frontend API base URL using the environment variable expected by the frontend code.

For a local backend, the API is typically:

```text
http://127.0.0.1:8000
```

Start the development server:

```powershell
npm run dev
```

Open:

[http://localhost:3000](http://localhost:3000)

## 🧪 Testing

Run tests from the `backend/` directory using the project's intended Python environment.

### Unit tests

```powershell
python -m pytest unit_tests/ -q
```

### Integration tests

```powershell
python -m pytest tests/ -x -q --tb=short
```

### Complete backend test run

```powershell
python -m pytest unit_tests/ tests/ -x -q --tb=short
```

See the [test report](docs/TEST_REPORT.md) for results from this branch.

## 🗺️ Roadmap

The following are potential future advancements. They should be marked complete only after implementation and verification.

### Phase 1 — Reliable core platform

- [x] Isolate combined-suite database initialization.
- [ ] Establish repeatable local development and test setup.
- [ ] Verify authentication and account recovery end to end.
- [ ] Add CI checks for tests, formatting, and static analysis.
- [ ] Document API error handling and environment configuration.

### Phase 2 — Smarter goal planning

- [ ] Break large goals into hierarchical milestones and subtasks.
- [ ] Add dependency-aware task ordering.
- [ ] Improve deadline feasibility checks and workload balancing.
- [ ] Allow users to regenerate or edit individual tasks.
- [x] Add explicit plan approval before committing proposed changes.
- [ ] Improve planner evaluation with repeatable benchmark scenarios.

### Phase 3 — Adaptive productivity

- [ ] Personalized planning based on user preferences.
- [ ] Rescheduling when tasks are missed or priorities change.
- [ ] Progress summaries and completion analytics.
- [ ] Daily and weekly planning reviews.
- [ ] Workload and capacity estimates.
- [ ] Explainable prioritization and recommendations.

### Phase 4 — Agentic workflows

- [ ] Tool-using planning agents with explicit permission boundaries.
- [ ] Multi-step workflows with observable execution state.
- [x] Require approval or a scoped grant for workflow task creation.
- [ ] Retry policies, timeouts, and idempotent tool execution.
- [ ] Execution traces and audit logs.
- [ ] Safe recovery from failed or partially completed workflows.

### Phase 5 — Integrations and intelligence

- [ ] Calendar-aware planning and availability.
- [ ] Configurable reminders and notifications.
- [ ] Broader integration workflows for supported Google services.
- [ ] Retrieval of relevant user-provided context where appropriate.
- [ ] Evaluation of planner quality, latency, and cost.
- [ ] User feedback loops for improving future plans.

### Phase 6 — Production readiness

- [ ] Automated CI/CD validation.
- [ ] Structured logs, metrics, and error monitoring.
- [ ] Rate-limit and abuse-resistance testing.
- [ ] Database backup and recovery procedures.
- [ ] Security review and dependency scanning.
- [ ] Accessibility and responsive UI audits.
- [ ] Performance and reliability testing.

## 🔒 Security Principles

AURA should follow these principles as it evolves:

- Keep credentials in environment variables or an appropriate secret manager.
- Use strong, unique production secrets.
- Enforce authorization on protected resources.
- Validate and constrain AI-generated content before persistence or execution.
- Request only the external-service permissions required.
- Require confirmation before consequential agent actions.
- Keep sensitive tokens out of logs and source control.
- Use HTTPS for deployed traffic.
- Test rate limits, error handling, and authorization boundaries.

## 🤝 Contributing

Contributions and focused improvements are welcome.

1. Fork the repository or create a feature branch.
2. Pull the latest changes before beginning work.
3. Make a small, focused change.
4. Run the relevant tests.
5. Review your changes with `git diff` and `git status`.
6. Commit with a descriptive message.
7. Open a pull request describing the change and its verification.

Suggested branch naming:

```text
feature/goal-milestones
fix/test-database-isolation
docs/api-setup-guide
```

## 📌 Project Links

- **Live application:** https://aura-autonomous-user-routine-assist.vercel.app
- **Backend API:** https://aura-backend-cz7k.onrender.com
- **API documentation:** https://aura-backend-cz7k.onrender.com/docs
- **GitHub repository:** https://github.com/rudraksha-sh/AURA-Autonomous-User-Routine-Assistant-Agentic-Ai-System

## 📜 License

No license has been specified in the repository documentation. Add a `LICENSE` file before distributing the project under a particular open-source license.

---

<p align="center">
  <strong>Plan with purpose. Execute with clarity. Improve continuously.</strong>
  <br />
  Built as AURA evolves toward a more capable autonomous routine assistant.
</p>

## AURA Glass and project showcase

The public landing page is `/`; authenticated workspaces include Goals, Tasks, Planner, Execution, Artifacts and Approvals. The shared header provides the theme selector (Light, Dark, System) and global approval inbox. `/about` presents the implemented architecture and agent/tool catalog. These interfaces use the AURA Glass tokens and component guidance in [docs/AURA_GLASS.md](docs/AURA_GLASS.md). Verified local screenshots are under `docs/evidence/`.
