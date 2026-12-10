<p align="center">
  <img src="docs/social-preview.png" alt="Highlight — AI-Powered SEO & AI Visibility SaaS Platform" width="100%">
</p>

<h1 align="center">Highlight</h1>
<p align="center">AI-Powered SEO & AI Visibility SaaS Platform</p>

<p align="center">
  Bridging traditional SEO with <b>Generative Engine Optimisation (GEO)</b> — get found by Google <i>and</i> by ChatGPT, Perplexity, and Google AI Overviews.
</p>

<p align="center">
  <a href="https://github.com/rao-sarib/HIGHLIGHT/actions/workflows/ci.yml"><img alt="CI" src="https://github.com/rao-sarib/HIGHLIGHT/actions/workflows/ci.yml/badge.svg"></a>
  <a href="./NOTICE.md"><img alt="All Rights Reserved" src="https://img.shields.io/badge/license-All%20Rights%20Reserved-lightgrey.svg"></a>
  <img alt="Next.js" src="https://img.shields.io/badge/Next.js-15-black?logo=next.js">
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-0.115-009688?logo=fastapi">
  <img alt="Python" src="https://img.shields.io/badge/Python-3.13-3776AB?logo=python&logoColor=white">
  <img alt="TypeScript" src="https://img.shields.io/badge/TypeScript-5.8-3178C6?logo=typescript&logoColor=white">
  <img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL-pgvector-4169E1?logo=postgresql&logoColor=white">
</p>

<p align="center">
  <a href="https://highlight-teal.vercel.app"><b>🔗 Live Demo</b></a> ·
  <a href="#screenshots">Screenshots</a> ·
  <a href="#installation">Installation</a> ·
  <a href="#future-roadmap">Roadmap</a>
</p>

---

## Table of Contents

- [Overview](#overview)
- [Key Features](#key-features)
- [Screenshots](#screenshots)
- [Tech Stack](#tech-stack)
- [Architecture Overview](#architecture-overview)
- [Installation](#installation)
- [Live Demo](#live-demo)
- [Future Roadmap](#future-roadmap)
- [Contributing](#contributing)
- [License](#license)
- [Team](#team)

---

## Overview

**Highlight** is a full-stack SaaS platform that automates website SEO audits and AI-assisted content generation, and — its core differentiator — scores **AI visibility**: how often a brand is *cited* inside AI-generated answers (ChatGPT, Perplexity, Google AI Overviews), not just how it ranks in classic Google search.

## Key Features

| | |
|---|---|
| 🔍 **SEO Audit & Fixes** | Crawls a whole site, scores site health, detects issues (missing H1s, thin content, missing alt text), and generates AI fix suggestions |
| ✍️ **Prompt Optimisation** | Turns a seed keyword into GEO-ready prompt variations with OpenAI |
| 📝 **AI Content Generation** | Generates blog posts, FAQs, and meta content grounded in a site's own indexed content via RAG |
| 👁️ **AI Visibility / GEO** | Live Share-of-Voice scans across Perplexity, ChatGPT, Google AI Overview, and Gemini — detects real citations |
| 📊 **Competitor Benchmarking** | Real Google SERP rankings plus keyword-density and semantic-gap comparison |
| 🔗 **Backlinks & Outreach** | Finds link-building prospects and drafts personalised outreach emails |
| 🧠 **LSI Keywords** | Extracts semantic keyword gaps from a site's indexed content |
| ♻️ **Content Refresh** | Scheduled workflow that periodically re-audits and flags stale content |
| 🚀 **Run Full Analysis** | One-click orchestrator that chains audit → prompts → visibility scan → an AI-generated action plan into a single Highlight Score |
| 📈 **Analytics** | Content metrics plus optional live Google Analytics 4 traffic charts |
| 💳 **Plans & Billing** | Free / Pro / Agency tiers with quota and feature gating |
| 🔐 **Auth & RBAC** | JWT auth, email verification, password reset, and role-based access control |

## Screenshots

<table>
<tr>
<td width="50%"><img src="docs/screenshots/landing-page.png" alt="Landing page"><p align="center"><sub>Landing page</sub></p></td>
<td width="50%"><img src="docs/screenshots/login.png" alt="Login"><p align="center"><sub>Login</sub></p></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/dashboard.png" alt="Dashboard"><p align="center"><sub>Dashboard</sub></p></td>
<td width="50%"><img src="docs/screenshots/create-project.png" alt="Create project"><p align="center"><sub>Create project</sub></p></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/website-audit.png" alt="SEO audit"><p align="center"><sub>SEO audit</sub></p></td>
<td width="50%"><img src="docs/screenshots/keyword-analysis.png" alt="Keyword analysis"><p align="center"><sub>Keyword analysis</sub></p></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/ai-content-generation.png" alt="AI content generation"><p align="center"><sub>AI content generation</sub></p></td>
<td width="50%"><img src="docs/screenshots/competitor-benchmarking.png" alt="Competitor benchmarking"><p align="center"><sub>Competitor benchmarking</sub></p></td>
</tr>
<tr>
<td width="50%"><img src="docs/screenshots/analytics.png" alt="Analytics"><p align="center"><sub>Analytics</sub></p></td>
<td width="50%"><img src="docs/screenshots/settings.png" alt="Account settings"><p align="center"><sub>Account settings</sub></p></td>
</tr>
</table>

More screens — registration, backlinks, outreach email generation, content refresh, SEO reports — are in [`docs/screenshots/`](docs/screenshots/).

## Tech Stack

| Layer | Technology |
|---|---|
| Frontend | Next.js 15 (App Router), React 19, TypeScript, Tailwind CSS, Zustand, Recharts |
| Backend | FastAPI (Python), SQLModel ORM |
| Database | PostgreSQL + `pgvector` (RAG embeddings) |
| Workflows | Temporal (background jobs, cron scheduling) |
| AI / LLM | OpenAI GPT-4o |
| GEO data sources | Perplexity, Google SERP, Gemini |
| Payments | Stripe |
| Cache / Queue | Redis |
| Containerisation | Docker + Docker Compose |
| Testing / CI | pytest · Cypress · GitHub Actions |
| Hosting (live) | Frontend on Vercel · Backend + worker on one Oracle Always Free VM · Postgres + Temporal on a second |

## Architecture Overview

```mermaid
flowchart TD
    User(["User"])
    Frontend["Next.js Frontend"]
    Backend["FastAPI Backend"]
    DB[("PostgreSQL")]
    Cache[("Redis")]
    Workers["Background Workers\n(Temporal)"]
    AI["OpenAI APIs"]

    User --> Frontend --> Backend
    Backend --> DB
    Backend --> Cache
    Backend --> Workers
    Workers --> DB
    Backend --> AI
    Workers --> AI
```

The browser only ever talks to the Next.js frontend, which proxies API requests to the FastAPI backend. The backend reads/writes PostgreSQL directly, uses Redis for caching, and hands off long-running or scheduled work (audits, content generation, refresh cycles) to Temporal background workers — which also call OpenAI and write their results back to PostgreSQL. In production, the frontend is deployed on Vercel and the rest runs on two Oracle Cloud Always Free instances via Docker Compose: one holds PostgreSQL and the Temporal server, the other the FastAPI backend and the Temporal worker. They are split because neither free instance has the memory for the whole stack; traffic between them stays inside the private network.

**Database schema** is managed by SQLModel's `create_all()` plus a small set of idempotent `ALTER TABLE ... IF NOT EXISTS` statements in the startup lifespan (`backend/app/main.py`), rather than a migration tool. This keeps deployment to a single `git pull` + restart with no migration step, at the cost of no down-migrations or version history — a deliberate trade-off for a project of this size. Alembic would be the natural next step if the schema churned across multiple environments.

**Outbound fetches are SSRF-guarded**: the crawler and scraper accept user-supplied URLs, so every fetch resolves the hostname and rejects loopback, link-local (including cloud metadata endpoints), and private ranges, re-validating on each redirect hop (`backend/app/core/url_guard.py`).

## Installation

### Prerequisites

| Tool | Min version |
|---|---|
| Docker Desktop | 24+ |
| Node.js | 20+ |
| Python | 3.11+ |
| Git | any |

### 1. Configure environment variables

Copy [`.env.example`](.env.example) to `.env` and fill in your own values (at minimum `OPENAI_API_KEY`):

```bash
cp .env.example .env        # Mac/Linux
copy .env.example .env      # Windows
```

Every key except `OPENAI_API_KEY` is optional — the app has graceful fallbacks for each. See `.env.example` for the full reference and where to get each key.

### 2. Start the stack via Docker

```bash
docker compose up --build
```

This starts the database, Redis, Temporal, the FastAPI backend, the Temporal worker, and the Next.js frontend. Open **http://localhost:3000**, sign up with any email, and create a project.

```bash
docker compose down           # stop, keep data
docker compose down -v        # stop and wipe all data
```

Two additional Compose files support production deployment: `docker-compose.prod.yml` (all-in-one, single server with a reverse proxy) and `docker-compose.ec2.yml` (backend-only, for a split frontend/backend deployment).

### 3. Run frontend and backend individually (optional, for local development)

```bash
# Database + infra
docker compose up db redis temporal temporal-ui -d

# Backend (in backend/, with a virtualenv)
pip install -r requirements.txt
uvicorn app.main:app --reload --host 127.0.0.1 --port 8000

# Temporal worker (second terminal, in backend/)
python -m app.temporal.worker

# Frontend (in frontend/)
npm install
npm run dev
```

## Live Demo

**🔗 https://highlight-teal.vercel.app**

Sign up with any email to explore. AI features call the live OpenAI, Perplexity, Serper, and Gemini APIs, so every score and generated page is real output — nothing is seeded or mocked.

> Running on a small cloud instance, so the first request after a quiet period can take a few seconds.

## Future Roadmap

- [x] Automated tests for core auth, access-control, and SSRF paths (pytest)
- [x] CI pipeline (lint, build, test on every pull request)
- [ ] Extend test coverage to the crawler, GEO scanning, and content services
- [ ] Self-serve Google Analytics 4 connection (currently requires manual setup)
- [ ] Production-ready Stripe billing (currently test-mode)
- [ ] Custom domain + HTTPS for the backend API
- [ ] Additional AI answer engines as GEO coverage expands
- [ ] Multi-locale / multi-language SEO support

## Contributing

This is a personal portfolio project and isn't currently open to external contributions. If you spot a bug, feel free to open an issue.

## License

This repository is source-available for portfolio and recruitment evaluation purposes only — it is **not** open source. All rights are reserved; no permission is granted to copy, modify, distribute, or reuse this code without prior written permission. See [`NOTICE.md`](NOTICE.md) for the full notice.

## Team

Built as a Final Year Project at HITEC University, Taxila, Pakistan, by a team of three.

| Contributor | Contribution |
|---|---|
| **Mohammad Sarib Ali** ([@rao-sarib](https://github.com/rao-sarib)) | Project lead — frontend (Next.js / React), database design, system integration, and deployment |
| **Eman Ali** | Backend — Python / FastAPI APIs and services |
| **Hamna Imran** | Reports and project documentation |

Documentation was a shared effort across the team.

> **On the commit history:** this repository was published from a single account
> after the project was complete, so `git log` reflects the publishing account
> rather than per-person authorship. The table above is the accurate split of
> work.

### My contributions

My own work on this project, as set out in the table above:

- **Project lead** — scope, planning, and coordination across the three of us.
- **Frontend** — the Next.js / React application: the dashboard, project views,
  the analysis and visibility pages, and the auth screens.
  See [`frontend/src/app/`](frontend/src/app/).
- **Database design** — the schema the application is built on: users, projects,
  page audits, generated content, embeddings, and scan history.
  See [`backend/app/models/`](backend/app/models/).
- **System integration** — wiring the frontend to the API, and the API to
  Postgres, pgvector, and the Temporal workflow engine.
- **Deployment** — Docker Compose for the split backend, the two-instance cloud
  setup, and the frontend hosting and proxy configuration.
  See [`docker-compose.oracle-app.yml`](docker-compose.oracle-app.yml),
  [`docker-compose.oracle-data.yml`](docker-compose.oracle-data.yml), and
  [`docs/DEPLOY_ORACLE.md`](docs/DEPLOY_ORACLE.md).

Since the project was submitted I have also done a **security pass on the
authentication flows**, which is mine alone:
stopping password-reset links from being returned in API responses, rejecting a
forged `Origin` header when building emailed links, making reset links
single-use, revoking other sessions when a password changes, and rate limiting
the auth endpoints. See
[`backend/app/api/v1/auth.py`](backend/app/api/v1/auth.py),
[`backend/app/core/rate_limit.py`](backend/app/core/rate_limit.py), and the
tests in [`backend/tests/test_auth_flows.py`](backend/tests/test_auth_flows.py).

The backend APIs and services were written by Eman Ali; the security pass above
changed parts of that code but is not a claim to have authored it.
