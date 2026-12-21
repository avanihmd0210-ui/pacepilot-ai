# VayuFit (`pacepilot-ai`)

> **AI fitness coach for hybrid athletes — Telegram bot + full interactive web dashboard.** Log strength sets, runs, or free `.gpx` exports (Strava optional), get deterministic sports-science analytics, inline AI Coach charts, an interactive dual-body muscle map, recovery readiness, and macro tracking.

![CI](https://img.shields.io/badge/CI-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)
![Python](https://img.shields.io/badge/Python-3.12+-3776AB?logo=python&logoColor=white)
![Vercel](https://img.shields.io/badge/Deploy-Vercel%20WSGI-000000?logo=vercel&logoColor=white)
![Gemini](https://img.shields.io/badge/LLM-Google%20Gemini-4285F4?logo=google&logoColor=white)

---

## Screenshots

![VayuFit Overview Dashboard](docs/screenshots/dashboard-overview.png)

| Interactive Dual-Body Muscle Map | Activity Detail Drawer & Briefing |
| --- | --- |
| ![Interactive Muscle Map](docs/screenshots/muscle-map.png) | ![Activity Detail Drawer](docs/screenshots/activity-drawer.png) |

| Telegram Endurance Chart (`e01`) | Telegram Strength Chart (`s01`) |
| --- | --- |
| ![Telegram Endurance Chart](docs/screenshots/telegram-endurance.png) | ![Telegram Strength Chart](docs/screenshots/telegram-strength.png) |

---

## Interactive Web Dashboard (`/dashboard`)

VayuFit ships with a responsive, dark/light-mode **sports-analytics web dashboard** served straight from `api/index.py` (zero extra Node build step):

- **KPI Overview Header:** Weekly/monthly distance, total time, elevation gain, average run pace, and activity count — each with period-over-period % delta, animated count-up numbers, and glowing Chart.js sparklines.
- **Interactive Charts (PNG exportable):**
  - `Endurance | Strength` toggle inside **Analytics**
  - Weekly **Training Volume** bar chart (`Distance | Time | Elevation` toggle)
  - Dual-axis **Pace & Heart Rate Trend** with scroll/drag zoom, hover tooltips, and `7D / 30D / 90D / 1Y / Custom` date selectors
  - **Training Load (CTL / ATL / TSB)** EWMA curves with Fresh / Optimal / Fatigued / Overtrained zones
  - **Heart-Rate Zone** donut with **Okabe-Ito** colorblind-safe palette toggle
  - 365-day GitHub-style **Consistency Calendar Heatmap** with current & longest streaks
  - **Strength Analytics View:** Lifting volume, working sets, Push/Pull & Upper/Lower balance ratios, **Volume by Muscle Group** horizontal bar chart, and interactive per-exercise **e1RM Progression** chart
  - **Personal Records** panel (endurance 5K / 10K / Half Marathon / longest run / biggest climb + strength PRs)
- **Activity Explorer, `.gpx` Upload & Detail Drawer:** Searchable, sortable, filterable, paginated table with CSV export; **+ Log Workout** supports manual strength paste, cardio entries, and free **`.gpx` file drag-and-drop upload** (pure-Python XML parser with Haversine distance, elevation gain, HR extraction, km splits, and route map). Clicking any row opens a slide-over drawer with a **Leaflet GPS route map**, elevation + HR stream chart, splits table, strength sets, and cached AI coach briefing.
- **AI Coach Panel & Interactive Chat:** Weekly summary, recovery guidance, and recommended next workout with reasoning — backed by safety guardrails (`TSB < -25` or `ACWR > 1.5` forces rest/easy day) and instant deterministic fallback — plus an interactive **Ask VayuFit AI Coach** chat bar that renders **inline Chart.js charts** right inside chat bubbles (e.g., bench press e1RM, HR zones, muscle balance, training load).
- **Plan & Goals:** Editable weekly Mon–Sun workout plan (`migrations/004_workout_plan.sql`) fed into AI Coach recommendations, plus weekly distance target, race date, distance, and target finish time (`migrations/003_athlete_goals.sql`) with animated SVG progress rings and Riegel projected finish time.
- **Interactive Muscle Map & Hybrid Tabs:**
  - Clickable **Front & Back SVG Muscle Strength & Recovery Map** wired to live strength volume data with `+ Log <Muscle> Set` shortcut
  - Dedicated **`Strength & PRs`** tab with Push/Pull & Upper/Lower balance marker bars, e1RM trends, and a full PR board
  - Dedicated **`Recovery`** tab with TSB-informed Readiness Score, soreness sliders, and 7-day HRV/RHR trend chart
  - Dedicated **`Diet & Meals`** tab with macro calculator, Veg Cut / Hybrid presets, and `localStorage`-persisted meal logging
- **UX & Accessibility:** Persistent left sidebar (`Overview`, `Analytics`, `Strength & PRs`, `Recovery`, `Diet & Meals`, `AI Coach`, `Activities`, `Plan & Goals`), mobile bottom navigation bar, **Alerts & Reminders** drawer, **Website Guide** drawer, **Invite Friends** drawer, **Deep Graphite & Racing Coral** dark theme + light theme toggle, `km`/`mi` unit toggle, keyboard navigation (`1–8`, `/`, `Escape`), ARIA labels, and `prefers-reduced-motion` support.

### Demo Mode (No Strava Account Required)

Explore a full year of deterministic running, cycling, and lifting data (complete with GPS polylines, splits, streams, and strength sets) right away:

```bash
python -c "from wsgiref.simple_server import make_server; from api.index import app; make_server('127.0.0.1', 8080, app).serve_forever()"
```

Open **`http://127.0.0.1:8080/dashboard?demo=1`** (or click **Demo Mode / Live Data** in the header anytime).

---

## Overview

**VayuFit** (`pacepilot-ai`) is a serverless, single-tenant coaching platform built for hybrid athletes. Use it **100% free** with manual strength/cardio logs, drag-and-drop **`.gpx` file uploads**, Telegram `/log` & `/demo`, or **Demo Mode** — Strava API webhooks are supported as an optional integration.

Its core design invariant is **zero LLM arithmetic**:
- All math (volume, bilateral dumbbell tonnage, e1RM, PRs, muscle ratios, Δt-weighted HR zones, aerobic decoupling, TRIMP, ACWR, splits, run classification) runs in pure Python.
- Google Gemini **only** interprets pre-computed JSON contexts, routes conversation turns, classifies unknown exercises once, and picks from an allowlisted 24-preset chart catalogue.

---

## Features

- **Real-time Strava webhooks (<200ms ack):** Constant-time validation, Postgres `event_log` idempotency (with rollback on enqueue error), and async Upstash QStash handoff.
- **Lifting parser (no Hevy Pro required):** Parses Hevy-synced Strava descriptions including `Set N: <weight> kg x <reps>`, lbs conversion, warm-up/failure/drop-set tags, boilerplate stripping, and bilateral dumbbell volume doubling.
- **Self-maintaining 3-tier muscle mapping:** Static JSON seed table → Postgres cache (`learned_exercise_muscles`) → one-time Gemini classification with confidence floor and `/muscles` manual overrides.
- **Full endurance analytics:** Δt-weighted HR zones (LTHR → HRmax priority), Pa:HR decoupling, Efficiency Factor, Banister TRIMP, ACWR injury-risk flags, grade-adjusted pace, splits, cadence doubling, and rule-based run classification.
- **24 dark-mode `matplotlib` charts:** 12 strength (`s01`–`s12`), 10 endurance (`e01`–`e10`), and 2 cross-sport (`x01`–`x02`) PNG presets rendered in memory.
- **30-minute sliding conversation memory:** Redis-backed focus tracking, pronoun detection with soft-confirmation prefix after expiry, DB-backed lookups, and live chart rendering inside chat turns.
- **Graceful deterministic fallbacks:** If `STRAVA_LLM_ANALYSIS_ENABLED=false`, Gemini hits its daily call cap, or the LLM errors out, VayuFit still sends computed metrics and charts.
- **Safe Telegram HTML renderer:** Converts restricted Markdown to escaped, whitelist-sanitized, tag-balanced, chunked HTML with plain-text 400 fallback.
- **Security by default:** Fernet-encrypted OAuth tokens at rest, Redis-locked token refresh, HS256 base64-body QStash JWT verification (with key-rotation support), constant-time comparisons, token cleanup on Strava deauth, and regex log redaction.
- **Scheduled jobs:** Daily expired raw-payload purge (`/api/cron/purge_cache`) and weekly summary digest (`/api/cron/weekly_digest`).

### Bot Commands

| Command | Description |
| --- | --- |
| `/start` | Welcome message and quick overview |
| `/help` | Full command reference |
| `/last` | Resend the most recent cached briefing (no duplicate DB writes) |
| `/week` | 7-day lifting volume, endurance distance, and session count |
| `/pr` | Recent personal records |
| `/chart [exercise]` | Render a progress chart (or let `ChartAgent` pick one) |
| `/compare` | Compare the active session against the previous occurrence |
| `/profile [field value]` | View/update `goal`, `max_hr`, `resting_hr`, `lthr`, `bodyweight_kg`, `weight_unit`, `distance_unit` |
| `/muscles [override]` | Inspect learned muscle mappings or save a protected manual override |
| `/forget` | Immediately clear active Redis conversation state |
| `/debug` | Show recent webhook event processing status |

---

## Architecture

```mermaid
flowchart LR
    Strava["Strava API / Webhooks"] -->|"GET/POST /api/webhook/strava"| WSGI["Vercel WSGI (api/index.py)"]
    Telegram["Telegram Bot API"] -->|"POST /api/webhook/telegram"| WSGI
    Browser["Owner Browser"] -->|"GET /api/oauth/strava/callback"| WSGI
    Cron["Vercel Cron"] -->|"GET /api/cron/*"| WSGI

    WSGI -->|"claim / dedupe"| EventLog["Postgres (event_log)"]
    WSGI -->|"publish (<200ms ack)"| QStash["Upstash QStash"]
    QStash -->|"POST /api/worker (JWT)"| Worker["Worker Pipeline"]

    Worker --> StravaFetch["Strava Client (activity, streams, laps)"]
    StravaFetch --> DataAgent["Data Agent + Pure Metrics"]
    DataAgent --> PG["Postgres (activities, sets, PRs, metrics, profile, muscles)"]
    Worker --> Redis["Upstash Redis (session, locks, call cap)"]
    Worker --> Gemini["Gemini Agents (orchestrator, analysts, chart picker, chat)"]
    Worker --> Charts["matplotlib (24 PNG presets)"]
    Worker --> Renderer["Telegram HTML Renderer"]
    Renderer --> Telegram
```

---

## Tech Stack

- **Runtime & Hosting:** Python 3.12, Vercel Python WSGI (`api.index:app`)
- **Database:** PostgreSQL (Neon or Supabase) via `psycopg[binary]`
- **Queue & Ephemeral State:** Upstash QStash + Upstash Redis REST API
- **LLM:** Google Gemini (`google-genai` SDK, structured Pydantic outputs)
- **Analytics & Charts:** `pydantic`, `pydantic-settings`, `numpy`, `matplotlib` (Agg backend)
- **Web Dashboard:** Zero-build-step HTML5 / CSS3 custom properties / ES6 Modules, `Chart.js` (+ zoom plugin), `Leaflet` (OpenStreetMap), **Deep Graphite & Racing Coral** theme + Okabe-Ito colorblind override
- **Security:** `cryptography` (Fernet), `pyjwt`, `hmac.compare_digest`, regex log redaction
- **Quality:** `pytest`, `pytest-cov`, `ruff`, `mypy`, GitHub Actions CI

---

## Repository Structure

```text
api/index.py             Single Vercel WSGI entrypoint (lazy init + create_app factory)
app/
  config.py              Centralized Pydantic settings (fails fast at runtime)
  agents/                Orchestrator, Data Agent, Strength/Endurance Analysts, Chart Agent, Conversation
  charts/                Dark theme + 24 presets (12 strength, 10 endurance, 2 cross)
  clients/               Strava (429/5xx retry + pagination), Gemini (daily cap), Telegram
  dashboard/             Dashboard aggregation service, AI insights/chat, Demo Mode generator
    static/              Zero-build UI (index.html, styles.css, app.js, charts.js, extras.js, api.js, format.js)
  memory/                30-min Redis session state and pronoun helpers
  metrics/               Pure-Python strength, endurance, EWMA load (CTL/ATL/TSB) & 3-tier muscle resolver
  models/                Typed Pydantic domain models & Gemini-compatible structured schemas
  parsers/               Hevy->Strava description parser + stdlib XML .gpx upload parser
  platform/              WSGI adapter & dependency-injection wiring
  prompts/               Versioned Markdown prompts + safe UTF-8 loader
  render/                Telegram Markdown -> escaped, balanced, chunked HTML renderer
  security/              Constant-time auth, Fernet cipher, QStash JWT verifier, log redaction
  storage/               Postgres repos, Redis client/lock, QStash publisher, OAuth state
  web/                   Transport-agnostic endpoint handlers (incl. /api/dashboard/*)
docs/screenshots/        Live dashboard & Telegram chart screenshots
migrations/              Idempotent SQL schema files (001–004)
scripts/                 apply_migrations, bootstrap_oauth, setup_*_webhook, backfill_history, delete_all_data
tests/                   Unit tests + WSGI integration tests (zero live credentials required)
Dockerfile               Production-ready Gunicorn container image
docker-compose.yml       Local Postgres + API dev stack
.github/workflows/ci.yml Lint (ruff) + type-check (mypy) + pytest coverage workflow
```

---

## Setup Instructions

### 1. Local Installation

```bash
git clone https://github.com/avanihmd0210-ui/pacepilot-ai.git
cd pacepilot-ai
python3.12 -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Generate required local secrets:

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"   # ENCRYPTION_KEY
python -c "import secrets; print(secrets.token_hex(32))"                                     # INTERNAL_API_SECRET
python -c "import secrets; print(secrets.token_hex(16))"                                     # STRAVA_VERIFY_TOKEN / TELEGRAM_WEBHOOK_SECRET
```

### 2. Run Quality Checks & Tests

```bash
ruff check api app scripts tests
mypy api app
pytest --cov=app --cov=api
```

### 3. Apply Database Migrations

```bash
python scripts/apply_migrations.py
```

### 4. Local Docker Compose (Optional)

```bash
docker compose up --build
```

### 5. Deploy to Vercel (Free Tier)

1. Push this repository to GitHub and import it in [Vercel](https://vercel.com/) (or run `vercel --prod`).
2. Add every variable from `.env.example` in **Vercel → Settings → Environment Variables**.
3. Also add `CRON_SECRET` set to the **exact same value** as `INTERNAL_API_SECRET`.
4. Set `APP_URL` to your deployed `https://<project>.vercel.app` URL and redeploy.
5. Connect Telegram (and optionally Strava if you have API access):
   ```bash
   python scripts/setup_telegram_webhook.py set
   # Optional (Strava API now requires a paid tier):
   python scripts/bootstrap_oauth.py
   python scripts/setup_strava_webhook.py create   # copy returned id into STRAVA_SUBSCRIPTION_ID & redeploy
   ```
6. Backfill historical activities (optional, paginated & idempotent):
   ```bash
   python scripts/backfill_history.py --days 90
   ```

---

## Environment Variables

See [`.env.example`](./.env.example) for the complete template.

| Group | Variables |
| --- | --- |
| **Telegram** | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_OWNER_CHAT_ID` |
| **Strava** *(optional)* | `STRAVA_CLIENT_ID`, `STRAVA_CLIENT_SECRET`, `STRAVA_VERIFY_TOKEN`, `STRAVA_ATHLETE_ID`, `STRAVA_API_BASE`, `STRAVA_SUBSCRIPTION_ID` |
| **Gemini** | `GEMINI_API_KEY`, `GEMINI_MODEL_ORCHESTRATOR`, `GEMINI_MODEL_ANALYST`, `GEMINI_MODEL_CONVERSATION`, `GEMINI_DAILY_CALL_CAP` |
| **Storage/Queue** | `DATABASE_URL`, `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN`, `QSTASH_TOKEN`, `QSTASH_CURRENT_SIGNING_KEY`, `QSTASH_NEXT_SIGNING_KEY` |
| **App/Guardrails** | `APP_URL`, `ENCRYPTION_KEY`, `INTERNAL_API_SECRET`, `CRON_SECRET`, `SESSION_TTL_SECONDS`, `LOG_LEVEL`, `STRAVA_LLM_ANALYSIS_ENABLED`, `STRAVA_CACHE_TTL_DAYS`, `BRIEFING_MIN_DURATION_SECONDS`, `BRIEFING_MIN_DISTANCE_METERS` |
| **Profile Defaults** | `MAX_HR`, `RESTING_HR`, `LTHR`, `BODYWEIGHT_KG`, `WEIGHT_UNIT`, `DISTANCE_UNIT`, `TRAINING_GOAL` |

---

## Privacy Note

For personal health/fitness data, consider using a billed Google AI Studio project rather than the free tier so prompts are not used for model improvement. Flip `STRAVA_LLM_ANALYSIS_ENABLED=false` anytime to run purely deterministic briefings.

---

## Future Improvements

- Optional Owner PIN / session auth gate for mutating `Live Data` endpoints on public Vercel deployments (while keeping Demo Mode open).
- Server-side Postgres persistence for Diet meal logs, custom reminders, and real wearable HRV/sleep sync.
- Multi-tenant user model with per-user OAuth tokens, Telegram chat IDs, and profiles.
- Live Postgres integration tests via Testcontainers in GitHub Actions CI.
