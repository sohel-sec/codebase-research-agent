# Codebase Research Agent

An AI-powered Django REST API that answers natural language questions about any GitHub repository by autonomously exploring the codebase using tool calling.

## Tech Stack

| Layer | Technology |
|---|---|
| Web Framework | Django 4.2 + Django REST Framework |
| Database | PostgreSQL 15 |
| Task Queue | Celery 5 + Redis 7 |
| LLM | OpenRouter — `meta-llama/Llama-3.1-8B-Instruct` (OpenAI-compatible) |
| Git Integration | GitPython (shallow clones) |
| Containerisation | Docker + Docker Compose |

---

## Quick Start

### 1. Clone and configure

```bash
git clone <your-repo-url>
cd codebase_research_agent
cp .env.example .env
# Edit .env — set OPENROUTER_API_KEY (free at https://openrouter.ai)
```

### 2. Start all services

```bash
docker compose up --build -d
```

This starts:
- **db** — PostgreSQL 15
- **redis** — Redis 7 (Celery broker)
- **web** — Django development server on port 8000
- **worker** — Celery worker for background agent tasks

### 3. Run migrations

```bash
docker compose exec web python manage.py migrate
```

### 4. Create a superuser (for Django admin)

```bash
docker compose exec web python manage.py createsuperuser
```

### 5. Generate sample data

Runs two real agent sessions (FastAPI + Celery repos). Takes 2–5 minutes. Uses OpenRouter — **no paid API credits required** with the default free Llama model.

```bash
docker compose exec web python scripts/seed_data.py
```

---

## API Usage

### Start a Research Session

```bash
curl -X POST http://localhost:8000/api/sessions/ \
  -H "Content-Type: application/json" \
  -d '{
    "repo_url": "https://github.com/tiangolo/fastapi",
    "question": "How does FastAPI handle dependency injection internally?"
  }'
```

Response (202 Accepted):
```json
{
  "id": "3fa85f64-5717-4562-b3fc-2c963f66afa6",
  "status": "pending",
  "repo_name": "tiangolo/fastapi",
  "question": "How does FastAPI handle dependency injection internally?",
  "created_at": "2024-01-15T10:30:00Z"
}
```

The session runs asynchronously. Poll for results:

### Poll for Results

```bash
curl http://localhost:8000/api/sessions/3fa85f64-5717-4562-b3fc-2c963f66afa6/
```

Response when complete:
```json
{
  "id": "3fa85f64-...",
  "status": "completed",
  "final_answer": "FastAPI's dependency injection is implemented in...",
  "total_input_tokens": 15420,
  "total_output_tokens": 892,
  "tool_calls": [...],
  "findings": [...]
}
```

### List Past Sessions

```bash
# All sessions
curl http://localhost:8000/api/sessions/

# Filter by repo
curl "http://localhost:8000/api/sessions/?repo_url=https://github.com/tiangolo/fastapi"

# Filter by status
curl "http://localhost:8000/api/sessions/?status=completed"
```

### List Repositories

```bash
curl http://localhost:8000/api/repos/
```

### Get All Findings for a Repo

```bash
curl http://localhost:8000/api/repos/<repo-id>/findings/
```

---

## All Endpoints

| Method | URL | Description |
|---|---|---|
| `POST` | `/api/sessions/` | Start a new research session |
| `GET` | `/api/sessions/` | List sessions (filterable by `repo_url`, `status`) |
| `GET` | `/api/sessions/<id>/` | Get session details + tool call log + findings |
| `GET` | `/api/repos/` | List all researched repositories |
| `GET` | `/api/repos/<id>/` | Get repository details |
| `GET` | `/api/repos/<id>/findings/` | All findings for a repository |

---

## Running Tests

Tests use mocked Celery tasks and a dedicated PostgreSQL test database — no real LLM calls are made.

```bash
# Inside Docker (recommended)
docker compose exec web pytest

# Locally (requires a running PostgreSQL instance matching .env)
pip install -r requirements.txt
pytest
```

---

## Django Admin

Visit [http://localhost:8000/admin/](http://localhost:8000/admin/) to browse:
- Repositories and their sessions
- Full tool call logs per session
- Findings with importance levels

---

## Architecture Overview

```
POST /api/sessions/
    └─► Creates ResearchSession (status=pending)
    └─► Dispatches Celery task → returns 202

Celery Worker:
    └─► Marks session running
    └─► AgentOrchestrator.run()
        ├─► RepoManager.prepare()  (clone/pull repo)
        ├─► get_previous_findings()  (prime context from DB)
        ├─► OpenAI-compatible tool-calling loop (max 25 iterations):
        │   ├─► list_files / read_file / search_code / find_definition / get_file_summary
        │   ├─► save_finding → writes Finding to DB
        │   ├─► get_previous_findings / list_past_sessions
        │   └─► finish_research → exits loop
        └─► Saves final_answer, marks completed
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `OPENROUTER_API_KEY` | (required) | OpenRouter API key — get one free at openrouter.ai |
| `OPENAI_MODEL` | `meta-llama/Llama-3.1-8B-Instruct` | Model name passed to OpenRouter |
| `SECRET_KEY` | (required) | Django secret key |
| `DB_NAME` | `codebase_agent` | PostgreSQL database name |
| `DB_USER` | `agent_user` | PostgreSQL user |
| `DB_PASSWORD` | `agent_password` | PostgreSQL password |
| `DB_HOST` | `db` | PostgreSQL host (`db` when running in Docker) |
| `REDIS_URL` | `redis://redis:6379/0` | Redis URL for Celery broker |
| `REPO_CACHE_DIR` | `/tmp/repo_cache` | Where repos are cloned (mounted as Docker volume) |
| `AGENT_MAX_ITERATIONS` | `25` | Max tool calls per session |
| `AGENT_MAX_INPUT_TOKENS` | `80000` | Token budget guard (defined, not yet enforced mid-loop) |
