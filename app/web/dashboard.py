"""Transport-agnostic HTTP handlers for the VayuFit web dashboard and JSON APIs."""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from app.dashboard import service
from app.storage.db import Database
from app.web.types import WebResponse

logger = logging.getLogger(__name__)

STATIC_DIR = Path(__file__).resolve().parent.parent / "dashboard" / "static"

_MIME_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
}


def _is_demo(query: dict[str, str], db: Database | None) -> bool:
    flag = (query.get("demo") or "").lower()
    if flag in {"1", "true", "yes"}:
        return True
    if flag in {"0", "false", "no"}:
        return db is None
    return db is None


def serve_static(filename: str) -> WebResponse:
    safe_name = Path(filename).name
    target = (STATIC_DIR / safe_name).resolve()
    if target.parent != STATIC_DIR.resolve() or not target.is_file():
        return WebResponse.json(404, {"error": "asset not found"})
    content_type = _MIME_TYPES.get(target.suffix.lower(), "application/octet-stream")
    headers = {"Cache-Control": "no-cache"}
    return WebResponse(status=200, body=target.read_bytes(), content_type=content_type, headers=headers)


def handle_overview(query: dict[str, str], *, db: Database | None) -> WebResponse:
    data = service.get_overview(
        db,
        range_key=query.get("range", "30d"),
        from_str=query.get("from"),
        to_str=query.get("to"),
        demo=_is_demo(query, db),
    )
    return WebResponse.json(200, data)


def handle_charts(query: dict[str, str], *, db: Database | None) -> WebResponse:
    data = service.get_charts_payload(
        db,
        range_key=query.get("range", "30d"),
        from_str=query.get("from"),
        to_str=query.get("to"),
        demo=_is_demo(query, db),
    )
    return WebResponse.json(200, data)


def handle_activities(query: dict[str, str], *, db: Database | None) -> WebResponse:
    try:
        min_km = float(query.get("min_km") or 0)
        page = int(query.get("page") or 1)
        limit = int(query.get("limit") or 20)
    except ValueError:
        return WebResponse.json(400, {"error": "invalid numeric query parameter"})

    data = service.get_activities_page(
        db,
        query=query.get("q", ""),
        sport=query.get("sport", ""),
        min_km=min_km,
        sort_by=query.get("sort", "start_date"),
        sort_dir=query.get("dir", "desc"),
        page=page,
        limit=limit,
        demo=_is_demo(query, db),
    )
    return WebResponse.json(200, data)


def handle_activity_detail(activity_id_raw: str, query: dict[str, str], *, db: Database | None) -> WebResponse:
    try:
        activity_id = int(activity_id_raw)
    except ValueError:
        return WebResponse.json(400, {"error": "invalid activity id"})

    detail = service.get_activity_detail(db, activity_id, demo=_is_demo(query, db))
    if detail is None:
        return WebResponse.json(404, {"error": "activity not found"})
    return WebResponse.json(200, detail)


def handle_export_csv(query: dict[str, str], *, db: Database | None) -> WebResponse:
    csv_text = service.export_activities_csv(db, demo=_is_demo(query, db))
    return WebResponse(
        status=200,
        body=csv_text.encode("utf-8"),
        content_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="vayufit_activities.csv"'},
    )


def handle_ai_insights(
    query: dict[str, str],
    *,
    db: Database | None,
    worker_deps: Any | None = None,
) -> WebResponse:
    gemini = None
    model = None
    llm_enabled = False
    if worker_deps is not None:
        llm_enabled = bool(getattr(worker_deps, "llm_analysis_enabled", False))
        analyst = getattr(worker_deps, "endurance_analyst", None)
        gemini = getattr(analyst, "_gemini", None)
        model = getattr(analyst, "_model", None)

    data = service.get_ai_insights(
        db,
        gemini=gemini,
        model=model,
        llm_enabled=llm_enabled,
        demo=_is_demo(query, db),
    )
    return WebResponse.json(200, data)


def handle_goals_get(query: dict[str, str], *, db: Database | None) -> WebResponse:
    overview = service.get_overview(db, range_key="7d", demo=_is_demo(query, db))
    return WebResponse.json(200, overview["goals"])


def handle_goals_post(query: dict[str, str], body: bytes, *, db: Database | None) -> WebResponse:
    try:
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            return WebResponse.json(400, {"error": "expected JSON object"})
        saved = service.save_goals(db, payload, demo=_is_demo(query, db))
    except (json.JSONDecodeError, ValueError) as exc:
        return WebResponse.json(400, {"error": str(exc)})
    except Exception:
        logger.exception("Failed saving athlete goals.")
        return WebResponse.json(500, {"error": "failed to save goals"})
    return WebResponse.json(200, saved)


def handle_plan_get(query: dict[str, str], *, db: Database | None) -> WebResponse:
    return WebResponse.json(200, {"days": service.get_workout_plan(db, demo=_is_demo(query, db))})


def handle_plan_post(query: dict[str, str], body: bytes, *, db: Database | None) -> WebResponse:
    try:
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            return WebResponse.json(400, {"error": "expected JSON object"})
        saved = service.save_workout_plan(db, payload, demo=_is_demo(query, db))
    except (json.JSONDecodeError, ValueError) as exc:
        return WebResponse.json(400, {"error": str(exc)})
    except Exception:
        logger.exception("Failed saving workout plan.")
        return WebResponse.json(500, {"error": "failed to save workout plan"})
    return WebResponse.json(200, saved)


def handle_log_workout_post(query: dict[str, str], body: bytes, *, db: Database | None) -> WebResponse:
    try:
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            return WebResponse.json(400, {"error": "expected JSON object"})
        saved = service.log_workout_from_dashboard(db, payload, demo=_is_demo(query, db))
    except (json.JSONDecodeError, ValueError) as exc:
        return WebResponse.json(400, {"error": str(exc)})
    except Exception:
        logger.exception("Failed logging workout from dashboard.")
        return WebResponse.json(500, {"error": "failed to log workout"})
    return WebResponse.json(200, saved)


def handle_chat_post(
    query: dict[str, str],
    body: bytes,
    *,
    db: Database | None,
    worker_deps: Any | None = None,
) -> WebResponse:
    try:
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            return WebResponse.json(400, {"error": "expected JSON object"})
        message = str(payload.get("message") or "")
        raw_history = payload.get("history")
        history = raw_history if isinstance(raw_history, list) else []

        gemini = None
        model = None
        fallback_model = None
        llm_enabled = False
        if worker_deps is not None:
            llm_enabled = bool(getattr(worker_deps, "llm_analysis_enabled", False))
            conv = getattr(worker_deps, "conversation", None)
            gemini = getattr(conv, "_gemini", None)
            model = getattr(conv, "_model", None)
            orch = getattr(worker_deps, "orchestrator", None)
            fallback_model = getattr(orch, "_model", None)

        reply = service.chat_with_coach(
            db,
            message=message,
            history=history,
            gemini=gemini,
            model=model,
            fallback_model=fallback_model,
            llm_enabled=llm_enabled,
            demo=_is_demo(query, db),
        )
    except (json.JSONDecodeError, ValueError) as exc:
        return WebResponse.json(400, {"error": str(exc)})
    except Exception:
        logger.exception("Dashboard AI coach chat failed.")
        return WebResponse.json(500, {"error": "failed to generate coach reply"})
    return WebResponse.json(200, reply)


def handle_strength_analytics(query: dict[str, str], *, db: Database | None) -> WebResponse:
    data = service.get_strength_analytics(
        db,
        range_key=query.get("range", "90d"),
        from_str=query.get("from"),
        to_str=query.get("to"),
        demo=_is_demo(query, db),
    )
    return WebResponse.json(200, data)


def handle_gpx_upload_post(query: dict[str, str], body: bytes, *, db: Database | None) -> WebResponse:
    try:
        payload = json.loads(body or b"{}")
        if not isinstance(payload, dict):
            return WebResponse.json(400, {"error": "expected JSON object"})
        saved = service.upload_gpx_activity(db, payload, demo=_is_demo(query, db))
    except (json.JSONDecodeError, ValueError) as exc:
        return WebResponse.json(400, {"error": str(exc)})
    except Exception:
        logger.exception("Failed uploading GPX activity.")
        return WebResponse.json(500, {"error": "failed to parse/save GPX file"})
    return WebResponse.json(200, saved)
