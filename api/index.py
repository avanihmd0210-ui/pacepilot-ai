"""Single Vercel Python WSGI entrypoint for VayuFit (pacepilot-ai).

Exposes `create_app(runtime)` for clean WSGI integration tests and a lazy
`app(environ, start_response)` callable for Vercel's Python runtime
(`[tool.vercel] entrypoint = "api.index:app"`).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.clients.telegram import TelegramClient
from app.config import Settings, get_settings
from app.platform.bootstrap import (
    build_database,
    build_queue,
    build_redis,
    build_token_store,
    build_worker_deps,
)
from app.platform.http_adapter import read_body, read_headers, read_query, wsgi_response
from app.security.auth import constant_time_eq
from app.security.redact import configure_logging
from app.storage.event_log import EventLog
from app.storage.oauth_state import consume_oauth_state
from app.web import cron, dashboard, oauth_callback, strava_webhook, telegram_webhook
from app.web import worker as worker_module
from app.web.types import WebResponse


@dataclass
class AppRuntime:
    settings: Settings
    db: Any
    redis: Any
    event_log: Any
    queue: Any
    token_store: Any
    telegram: Any
    worker_deps: Any
    worker_url: str


_default_runtime: AppRuntime | None = None


def _build_default_runtime() -> AppRuntime:
    settings = get_settings()
    configure_logging(settings.log_level)
    db = build_database(settings)
    redis = build_redis(settings)
    token_store = build_token_store(settings, db)
    telegram = TelegramClient(settings.telegram_bot_token)
    return AppRuntime(
        settings=settings,
        db=db,
        redis=redis,
        event_log=EventLog(db),
        queue=build_queue(settings),
        token_store=token_store,
        telegram=telegram,
        worker_deps=build_worker_deps(
            settings,
            db=db,
            redis=redis,
            telegram=telegram,
            token_store=token_store,
        ),
        worker_url=f"{settings.app_url}/api/worker",
    )


def _check_cron_auth(headers: dict[str, str], secret: str) -> bool:
    return constant_time_eq(headers.get("Authorization", ""), f"Bearer {secret}")


def _route_get(path: str, environ: dict, rt: AppRuntime) -> WebResponse:
    if path in {"/", "/health", "/api/health"}:
        return WebResponse.json(
            200,
            {
                "service": "pacepilot-ai",
                "brand": "VayuFit",
                "status": "ok",
                "strava_enabled": rt.settings.strava_enabled,
            },
        )

    if path in {"/dashboard", "/dashboard/"}:
        return dashboard.serve_static("index.html")

    if path.startswith("/dashboard/static/"):
        return dashboard.serve_static(path.removeprefix("/dashboard/static/"))

    if path == "/api/dashboard/overview":
        return dashboard.handle_overview(read_query(environ), db=rt.db)

    if path == "/api/dashboard/charts":
        return dashboard.handle_charts(read_query(environ), db=rt.db)

    if path == "/api/dashboard/strength":
        return dashboard.handle_strength_analytics(read_query(environ), db=rt.db)

    if path == "/api/dashboard/activities":
        return dashboard.handle_activities(read_query(environ), db=rt.db)

    if path.startswith("/api/dashboard/activities/"):
        activity_id = path.removeprefix("/api/dashboard/activities/")
        return dashboard.handle_activity_detail(activity_id, read_query(environ), db=rt.db)

    if path == "/api/dashboard/export.csv":
        return dashboard.handle_export_csv(read_query(environ), db=rt.db)

    if path == "/api/dashboard/ai-insights":
        return dashboard.handle_ai_insights(read_query(environ), db=rt.db, worker_deps=rt.worker_deps)

    if path == "/api/dashboard/goals":
        return dashboard.handle_goals_get(read_query(environ), db=rt.db)

    if path == "/api/dashboard/plan":
        return dashboard.handle_plan_get(read_query(environ), db=rt.db)

    if path == "/api/webhook/strava":
        if not rt.settings.strava_enabled:
            return WebResponse.json(503, {"error": "strava integration disabled"})
        return strava_webhook.handle_get(
            read_query(environ),
            verify_token=rt.settings.strava_verify_token,
        )

    if path == "/api/oauth/strava/callback":
        if not rt.settings.strava_enabled:
            return WebResponse.json(503, {"error": "strava integration disabled"})
        return oauth_callback.handle_get(
            read_query(environ),
            consume_state=lambda state: consume_oauth_state(rt.redis, state),
            client_id=rt.settings.strava_client_id,
            client_secret=rt.settings.strava_client_secret,
            token_store=rt.token_store,
        )

    if path == "/api/cron/purge_cache":
        if not _check_cron_auth(read_headers(environ), rt.settings.internal_api_secret):
            return WebResponse.json(401, {"error": "unauthorized"})
        return WebResponse.json(200, {"purged_rows": cron.purge_expired_activities(rt.db)})

    if path == "/api/cron/weekly_digest":
        if not _check_cron_auth(read_headers(environ), rt.settings.internal_api_secret):
            return WebResponse.json(401, {"error": "unauthorized"})
        stats = cron.compute_weekly_stats(rt.db)
        rt.telegram.send_markdown(rt.settings.telegram_owner_chat_id, cron.weekly_digest_text(**stats))
        return WebResponse.json(200, stats)

    return WebResponse.json(404, {"error": "not found"})


def _route_post(path: str, environ: dict, rt: AppRuntime) -> WebResponse:
    if path == "/api/dashboard/goals":
        return dashboard.handle_goals_post(read_query(environ), read_body(environ), db=rt.db)

    if path == "/api/dashboard/plan":
        return dashboard.handle_plan_post(read_query(environ), read_body(environ), db=rt.db)

    if path == "/api/dashboard/workouts":
        return dashboard.handle_log_workout_post(read_query(environ), read_body(environ), db=rt.db)

    if path == "/api/dashboard/gpx":
        return dashboard.handle_gpx_upload_post(read_query(environ), read_body(environ), db=rt.db)

    if path == "/api/dashboard/chat":
        return dashboard.handle_chat_post(
            read_query(environ),
            read_body(environ),
            db=rt.db,
            worker_deps=rt.worker_deps,
        )

    if path == "/api/webhook/strava":
        if not rt.settings.strava_enabled or rt.settings.strava_athlete_id is None:
            return WebResponse.json(200, {"status": "strava_disabled"})
        return strava_webhook.handle_post(
            read_body(environ),
            expected_subscription_id=rt.settings.strava_subscription_id or -1,
            expected_athlete_id=rt.settings.strava_athlete_id,
            event_log=rt.event_log,
            queue=rt.queue,
            worker_url=rt.worker_url,
        )

    if path == "/api/webhook/telegram":
        return telegram_webhook.handle_post(
            read_headers(environ),
            read_body(environ),
            webhook_secret=rt.settings.telegram_webhook_secret,
            owner_chat_id=rt.settings.telegram_owner_chat_id,
            queue=rt.queue,
            worker_url=rt.worker_url,
            dedupe_store=rt.redis,
        )

    if path == "/api/worker":
        return worker_module.handle_post(
            read_headers(environ),
            read_body(environ),
            endpoint_url=rt.worker_url,
            current_signing_key=rt.settings.qstash_current_signing_key,
            next_signing_key=rt.settings.qstash_next_signing_key,
            deps=rt.worker_deps,
        )

    return WebResponse.json(404, {"error": "not found"})


def create_app(runtime: AppRuntime):
    """Build a WSGI callable bound to the provided `AppRuntime`."""

    def wsgi_app(environ: dict, start_response):
        method = environ.get("REQUEST_METHOD", "GET")
        path = environ.get("PATH_INFO", "")

        if method == "GET":
            response = _route_get(path, environ, runtime)
        elif method == "POST":
            response = _route_post(path, environ, runtime)
        else:
            response = WebResponse.json(405, {"error": "method not allowed"})

        return wsgi_response(response, start_response)

    return wsgi_app


def app(environ: dict, start_response):
    """Default Vercel WSGI entrypoint (lazily initialized once per process)."""
    global _default_runtime
    if _default_runtime is None:
        _default_runtime = _build_default_runtime()
    return create_app(_default_runtime)(environ, start_response)
