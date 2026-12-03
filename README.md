# MergeMind

An AI-powered pull request review pipeline for GitHub. When a pull request is opened or updated, MergeMind reviews the changed code and posts one structured comment with bugs, security issues and suggested fixes.

[![CI](https://github.com/Vanishagupta18/mergemind/actions/workflows/ci.yml/badge.svg)](https://github.com/Vanishagupta18/mergemind/actions/workflows/ci.yml)

### [Watch the demo](https://drive.google.com/file/d/1ehzNydCVHrrnP9Spo90DaNCP79a1rFFG/view?usp=sharing)

---

## Contents

- [Overview](#overview)
- [Features](#features)
- [How it works](#how-it-works)
- [Example review](#example-review)
- [Tech stack](#tech-stack)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [API](#api)
- [Project structure](#project-structure)
- [Testing](#testing)
- [Design decisions](#design-decisions)
- [Limitations and roadmap](#limitations-and-roadmap)
- [Author](#author)

---

## Overview

Manual code review is slow, and small pull requests can wait hours for a first look. Generic "AI, review my code" prompts often make this worse: a vague prompt will say "no issues found" about a function called `add` that actually subtracts.

MergeMind fixes this with an **intent check**. For every function, the model first compares what the name and signature promise with what the body really does, and only then scans for other problems.

MergeMind does the first pass only. It never merges anything, and a human makes the final decision.

## Features

- **Intent-checking prompt.** Mismatches between a function's name and its behaviour are flagged as critical.
- **Language-aware checks.** Python, JavaScript, TypeScript and Java each have their own checklist (for example mutable default arguments in Python, or `==` versus `===` in JavaScript). Other languages use a generic checklist.
- **Per-file review.** The diff is split by file. Lockfiles, `node_modules` and minified or generated files are skipped. Each file is reviewed on its own, and the results are merged into one report.
- **No duplicate work.** Every file diff is SHA-256 hashed. An unchanged file is never sent to OpenAI twice, and the same comment is never posted twice.
- **Safe retries.** Timeouts, rate limits and 5xx errors retry with exponential backoff. Malformed AI output is marked as failed instead of being retried.
- **Secure webhook.** Requests must carry a valid HMAC-SHA256 signature, and repositories can be allowlisted.
- **Dashboard.** A Next.js app shows review history, per-repository statistics and a detail page for each review.
- **Tested.** 38 unit tests run on GitHub Actions for every push and pull request.

## How it works

```mermaid
flowchart TD
    A[Pull request opened or updated] --> B[GitHub webhook]
    B --> C[FastAPI verifies signature]
    C --> D[Job queued in Redis]
    D --> E[Celery worker fetches the diff]
    E --> F[Split by file and filter]
    F --> G{Diff already reviewed?}
    G -->|Yes| H[Reuse saved result]
    G -->|No| I[Review with GPT-4o-mini]
    H --> J[Merge results]
    I --> J
    I --> K[(PostgreSQL)]
    J --> L[Post one comment on the PR]
    K --> M[Next.js dashboard]
```

1. A pull request is opened, updated or reopened.
2. GitHub sends a webhook to `POST /webhook`.
3. FastAPI verifies the `X-Hub-Signature-256` header and checks the repository allowlist.
4. A Celery task is queued through Redis, and the webhook returns immediately.
5. The worker downloads the diff, splits it by file and filters out generated files.
6. Each file is reviewed with a language-specific prompt, unless an identical diff was already reviewed.
7. The results are stored in PostgreSQL and merged into one report.
8. One comment is posted on the pull request, and the dashboard reads the stored reviews.

The queue is there because AI reviews are slow and GitHub expects a quick webhook response. The webhook only validates and enqueues. The worker does the heavy work in the background.

## Example review

This is the comment MergeMind posts on a pull request:

```markdown
## MergeMind Review

**Overall Score: 7.0/10**

Files reviewed: `app.py`

### Critical Bugs
- `app.py` (line 3): Function `divide` does not implement division, the body uses multiplication (Confidence: High)

### Suggested Fixes
- `app.py` — Change `return a * b` to `return a / b`

---
Reviewed automatically by MergeMind (GPT-4o-mini)
```

Security, logic and performance findings appear in their own sections when there are any.

## Tech stack

- **Backend:** Python, FastAPI
- **Background jobs:** Celery and Redis
- **AI:** OpenAI GPT-4o-mini with JSON output
- **Database:** PostgreSQL with SQLAlchemy
- **Integration:** GitHub REST API and webhooks
- **Dashboard:** Next.js, React, TypeScript, Tailwind CSS
- **Tooling:** Docker Compose, pytest, GitHub Actions

## Getting started

### Prerequisites

- Python 3.12 and Node.js 20 or newer
- Docker
- An OpenAI API key
- A GitHub token that can read pull requests and comment on them (a classic token with the `repo` scope is the simplest)
- [ngrok](https://ngrok.com), to expose your local webhook to GitHub

### 1. Start PostgreSQL and Redis

```bash
docker compose up -d
```

PostgreSQL is available on host port `5433`. Redis uses port `6379` by default. If that port is taken, create a `.env` file in the repository root containing `REDIS_PORT=6381`, and use the same port in `REDIS_URL`.

### 2. Set up the backend

```bash
cd backend
python -m venv venv
pip install -r requirements.txt
```

Activate the virtual environment first (`.\venv\Scripts\activate` on Windows, `source venv/bin/activate` on macOS and Linux). Then copy `.env.example` to `.env` and fill in your values.

### 3. Run the API and the worker

Use two terminals, both inside `backend/`:

```bash
uvicorn main:app --reload --port 8000
celery -A worker worker --loglevel=info
```

On Windows, add `--pool=solo` to the Celery command. The database tables are created automatically on startup. Opening `http://localhost:8000/` should return `{"status": "server is alive"}`.

### 4. Connect GitHub

Expose the API:

```bash
ngrok http 8000
```

In your test repository, open **Settings > Webhooks > Add webhook** and set:

- **Payload URL:** `https://<your-ngrok-address>/webhook`
- **Content type:** `application/json`
- **Secret:** the same value as `GITHUB_WEBHOOK_SECRET`
- **Events:** Pull requests

Now open or update a pull request in that repository. The review comment appears after a few seconds.

### 5. Run the dashboard

```bash
cd frontend
npm install
npm run dev
```

The dashboard runs at `http://localhost:3000` and talks to `http://localhost:8000` in development. For a deployed frontend, set `NEXT_PUBLIC_API_URL`. If the backend is offline, the dashboard shows a saved demo snapshot and labels it clearly. You can regenerate that snapshot with `node scripts/export-demo.mjs` while the backend is running.

### One-command start in VS Code

`.vscode/tasks.json` includes a **Start Project** task (Ctrl+Shift+B) that starts Docker, FastAPI, Celery and ngrok together. It uses Windows paths. The dashboard still needs `npm run dev` in its own terminal.

## Configuration

Backend settings are environment variables. See `backend/.env.example`.

| Variable | Required | Default | Purpose |
|---|---|---|---|
| `DATABASE_URL` | Yes | none | PostgreSQL connection string |
| `REDIS_URL` | Yes | none | Celery broker |
| `OPENAI_API_KEY` | Yes | none | Used for reviews |
| `GITHUB_TOKEN` | Yes | none | Fetch diffs and post comments |
| `GITHUB_WEBHOOK_SECRET` | Yes | none | Shared secret for signature checks |
| `ALLOWED_REPOS` | Recommended | empty | Comma-separated `owner/repo` list |
| `FRONTEND_ORIGINS` | No | `http://localhost:3000` | Allowed CORS origins |
| `MAX_FILES_PER_PR` | No | `10` | Files reviewed per pull request |
| `MAX_DIFF_CHARS_PER_FILE` | No | `3000` | Diff characters sent per file |
| `MAX_RETRIES` | No | `3` | Retries for temporary failures |
| `RETRY_BACKOFF_BASE` | No | `2` | Backoff base in seconds |
| `OPENAI_TIMEOUT` | No | `30` | OpenAI timeout in seconds |

If `ALLOWED_REPOS` is empty, any repository that sends a valid signature is processed, so set it explicitly. Secrets are read from the environment only, and `.env` is gitignored.

## API

| Method | Path | Description |
|---|---|---|
| POST | `/webhook` | GitHub pull request events (signature required) |
| GET | `/` | Health check |
| GET | `/api/stats` | Totals and the 10 most recent reviews |
| GET | `/api/repos` | Per-repository statistics |
| GET | `/api/reviews` | The latest 100 reviews |
| GET | `/api/reviews/{id}` | One review with the full AI output |

## Project structure

```
mergemind/
├── backend/
│   ├── main.py              # FastAPI: webhook and dashboard API
│   ├── worker.py            # Celery task: fetch, filter, review, merge, post
│   ├── openai_client.py     # OpenAI call
│   ├── language_prompts.py  # Intent-check prompt and language checklists
│   ├── diff_parser.py       # Splits a diff into per-file chunks
│   ├── file_filters.py      # Skips lockfiles, vendor and generated files
│   ├── idempotency.py       # Diff and batch hashing
│   ├── github_client.py     # Fetch diffs, format and post comments
│   ├── models.py            # Database schema
│   ├── tests/               # pytest suite
│   ├── test_diff_parser.py  # Manual script
│   └── test_prompt.py       # Manual script (calls OpenAI)
├── frontend/                # Next.js dashboard
├── .github/workflows/       # CI
└── docker-compose.yml       # PostgreSQL and Redis
```

## Testing

```bash
cd backend
pip install pytest
pytest
```

The 38 unit tests need no database, Redis, OpenAI key or network. They cover:

- diff parsing and file filtering
- diff and batch hashing
- prompt and language selection
- GitHub client error handling
- pull request comment formatting
- a regression test that the full diff is never truncated before it is split by file

GitHub Actions runs them on every push and pull request. End-to-end behaviour was checked against a separate test repository with intentionally planted bugs: [codereview-test](https://github.com/Vanishagupta18/codereview-test).

## Design decisions

- **Queue instead of inline processing.** The webhook stays fast, and slow or failing AI calls cannot affect the web server.
- **Two levels of idempotency.** The per-file diff hash avoids paying for the same AI call twice. The per-batch hash avoids posting the same comment twice when a task retries.
- **Retry only temporary failures.** Timeouts, rate limits and server errors usually succeed later. Broken JSON from the model would likely repeat, so it is marked as failed and the other files still get reviewed.
- **Clear status lifecycle.** Each file review moves through `pending`, `processing`, `retrying` and then `completed` or `failed`, with the retry count and last error saved.
- **Limits applied after the split.** The full diff is fetched first, then each file is capped, so later files are not silently dropped.
- **Lazy OpenAI client.** A missing API key fails clearly when a review starts, instead of crashing the whole service at startup.
- **Read-only dashboard API.** Only GET requests are allowed, and only from the configured frontend origins.

## Limitations and roadmap

Current limitations:

- Each file is reviewed from its own diff only, so mistakes that span several files are unlikely to be caught.
- Diffs are capped per file and per pull request, which can lower quality on very large changes.
- A file that still fails after retries is recorded as failed and left out of the comment.
- Findings are grouped by category instead of carrying a separate severity field.
- The Celery worker flow is not covered by automated tests yet.
- The backend is not hosted continuously, because every review uses paid OpenAI credits. It was deployed on Railway with the dashboard on Vercel and tested end to end. The demo video shows the full flow.

Planned next:

- Repository-aware context, so reviews can reference related files
- Inline, line-level review comments on GitHub
- More languages
- Integration tests for the worker, and CI for the frontend
- Multi-user authentication for the dashboard

## Author

Built by **Vanisha**, a B.Tech Computer Science student interested in full-stack and AI engineering.

GitHub: [@Vanishagupta18](https://github.com/Vanishagupta18)

## License

MIT. See [LICENSE](./LICENSE).