# Architecture & Engineering Decisions (`pacepilot-ai` / VayuFit)

This log records key architectural choices, trade-offs, and bug fixes built into **VayuFit** (`pacepilot-ai`).

---

## 1. Single Source of Truth: Strava API Descriptions for Lifting
- Strength training data is parsed directly from Hevy-synced Strava activity descriptions (`app/parsers/hevy_strava_description.py`) instead of calling the Hevy Pro API.
- Benefits: zero paid Hevy Pro requirement and eliminates cross-provider activity matching.
- Guardrails:
  - Matches `\bhevy` boilerplate anywhere on a line (handles `Logged with hevyapp.com`).
  - Drops zero-set headers/notes with explicit warnings rather than creating phantom exercises.
  - Doubles tonnage volume for bilateral dumbbell lifts (`is_bilateral_dumbbell`) while keeping `top_set_weight_kg` and `e1rm` per-hand to match lifter conventions.

## 2. Zero LLM Arithmetic
- All strength and endurance calculations live in pure Python (`app/metrics/strength.py`, `app/metrics/endurance.py`).
- Heart-rate zone durations are strictly **Δt-weighted** between timestamps rather than raw sample counts.
- LLM agents receive pre-computed JSON contexts and only interpret metrics or choose from the allowlisted 24-chart catalogue.

## 3. Gemini Structured-Output Schema Compatibility
- Gemini Developer API rejects JSON schemas requiring `additionalProperties` (arbitrary `dict[str, str]` fields).
- `OrchestratorOutput.resolved_pronouns` and `ChartSelection.params` use explicit array-of-objects Pydantic models (`list[PronounResolution]`, `list[ChartParam]`).

## 4. Three-Tier Exercise Muscle Resolution
1. Static seed table (`app/metrics/muscle_mapping.json`) with synonym and safe-qualifier normalization.
2. PostgreSQL cache (`learned_exercise_muscles`).
3. One-time Gemini classification validated against `ALLOWED_GROUPS` and a `0.4` confidence floor. Manual overrides (`source = 'manual'`, editable via `/muscles`) are never overwritten by automatic runs.

## 5. Single Vercel WSGI Entrypoint & Lazy Cold-Start Wiring
- Vercel's Python runtime requires a single declared ASGI/WSGI entrypoint (`[tool.vercel] entrypoint = "api.index:app"`).
- `api/index.py` routes to transport-agnostic handlers under `app/web/*`, configures secret-redacting logging on initialization, and exposes `create_app(runtime)` for full WSGI integration tests without live credentials.

## 6. Reliability & Data Integrity Fixes Over Naive Implementations
- **Idempotent session writes:** `record_strength_session` and `record_endurance_session` delete and replace child rows (`exercise_sets`, `personal_records`, `metrics`) inside one transaction per `strava_id`.
- **Active cache expiry:** `activities.expires_at` is populated on insert/upsert so `/api/cron/purge_cache` actually clears stale `raw_json` payloads.
- **Safe QStash enqueue rollback:** If `queue.publish()` fails inside `/api/webhook/strava`, `event_log.release_claim()` removes the stuck `processing` row so Strava retries are not silently dropped.
- **Base64 QStash JWT verification:** `verify_qstash_signature()` validates `body` against normalized URL-safe base64 SHA-256 digest bytes (never hex) across both current and next signing keys.
- **Deterministic fallbacks:** When `STRAVA_LLM_ANALYSIS_ENABLED=false` or Gemini hits its daily cap/errors, VayuFit still sends a complete metrics breakdown and chart PNG.
- **Live conversation charts:** `ChartAgent` is wired into `_handle_conversation_turn` to render and deliver PNG charts directly during chat.
- **Real endurance load window:** Live endurance briefings compute 7-day acute load, 28-day chronic load, and 28-day median distance from Postgres rather than passing zero placeholders.
- **Token cleanup on deauth:** `process_strava_deauthorized()` deletes revoked Strava tokens from Postgres via `token_store.clear()`.
- **Telegram `update_id` dedupe:** Prevents duplicate processing of retried Telegram webhook deliveries.
- **Strava HTTP 429/5xx backoff & pagination:** `StravaClient` retries transient failures with backoff and exposes `list_all_activities()` for multi-page backfills.

## 7. Strava API Base URL Note
- `STRAVA_API_BASE` is configurable via environment variable (currently `https://www.strava.com/api/v3`; update to `https://api-v3.strava.com` per Strava's migration schedule).
