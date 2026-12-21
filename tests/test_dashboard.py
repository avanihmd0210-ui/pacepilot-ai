from __future__ import annotations

import io
import json
from datetime import date, timedelta

from cryptography.fernet import Fernet

from api.index import AppRuntime, create_app
from app.config import Settings
from app.dashboard.ai_insights import generate_dashboard_insights
from app.dashboard.service import get_activities_page, get_charts_payload, get_overview
from app.metrics.load import (
    classify_form_zone,
    compute_ctl_atl_tsb,
    compute_pct_change,
    compute_streaks,
    downsample_series,
    estimate_race_readiness,
    proxy_daily_load,
)
from app.parsers.gpx import parse_gpx
from app.web import dashboard


def test_ctl_atl_tsb_and_form_zones() -> None:
    assert classify_form_zone(20.0) == "fresh"
    assert classify_form_zone(0.0) == "optimal"
    assert classify_form_zone(-15.0) == "fatigued"
    assert classify_form_zone(-30.0) == "overtrained"

    start = date(2026, 1, 1)
    loads = {start + timedelta(days=i): 60.0 for i in range(42)}
    curve = compute_ctl_atl_tsb(loads, start_day=start, end_day=start + timedelta(days=41))
    assert len(curve) == 42
    assert curve[-1].ctl > 0
    assert curve[-1].atl > curve[-1].ctl  # ATL reacts faster to sudden sustained load


def test_proxy_load_deltas_streaks_readiness_and_downsample() -> None:
    assert proxy_daily_load(distance_m=10000, duration_s=3000, trimp=88.5, sport_type="Run") == (88.5, "trimp")
    assert proxy_daily_load(distance_m=10000, duration_s=3000, trimp=None, sport_type="Run")[1] == "distance_proxy"
    assert proxy_daily_load(distance_m=0, duration_s=3600, trimp=None, sport_type="WeightTraining")[1] == "duration_proxy"

    assert compute_pct_change(120, 100) == 20.0
    assert compute_pct_change(50, 0) is None

    today = date(2026, 7, 26)
    days = {today, today - timedelta(days=1), today - timedelta(days=2), today - timedelta(days=5)}
    cur, longest = compute_streaks(days, today=today)
    assert cur == 3
    assert longest == 3

    ready = estimate_race_readiness(
        weekly_distance_km=40.0,
        weekly_goal_km=40.0,
        latest_tsb=2.0,
        best_recent_pace_s_per_km=295.0,
        race_distance_km=21.1,
        race_target_time_s=6600,
    )
    assert int(ready["readiness_pct"] or 0) >= 80
    assert ready["projected_time_s"] is not None

    raw = [{"i": i} for i in range(250)]
    ds = downsample_series(raw, max_points=50)
    assert len(ds) == 50
    assert ds[0]["i"] == 0 and ds[-1]["i"] == 249


def test_ai_insights_guardrail_triggers_on_high_fatigue() -> None:
    res = generate_dashboard_insights(
        cache_key="test-guardrail-high-fatigue",
        weekly_distance_km=60.0,
        weekly_goal_km=40.0,
        sessions_7d=6,
        total_volume_kg_7d=12000.0,
        tsb=-28.5,
        form_zone="overtrained",
        acwr=1.62,
        training_goal="Half marathon",
        llm_enabled=False,
    )
    assert res["guardrail_triggered"] is True
    assert "Rest Day" in res["recommended_workout_title"]


def test_dashboard_demo_service_and_path_traversal_guard() -> None:
    overview = get_overview(None, range_key="30d", demo=True)
    assert overview["demo"] is True
    assert overview["kpis"]["activity_count"]["value"] > 0

    charts = get_charts_payload(None, range_key="90d", demo=True)
    assert len(charts["weekly_volume"]) > 0
    assert len(charts["training_load"]) > 0
    assert len(charts["hr_zones"]) == 5
    assert len(charts["personal_records"]) >= 4

    page = get_activities_page(None, sport="Run", min_km=5.0, sort_by="distance_m", sort_dir="desc", page=1, limit=10, demo=True)
    assert page["total"] > 0
    assert all(item["sport_type"] == "Run" for item in page["items"])

    bad_asset = dashboard.serve_static("../../config.py")
    assert bad_asset.status == 404


def test_dashboard_wsgi_endpoints_end_to_end() -> None:
    cfg = Settings(
        telegram_bot_token="123456789:AAFakeBotTokenForUnitTests0000000000",
        telegram_webhook_secret="t" * 24,
        telegram_owner_chat_id=42,
        gemini_api_key="AIzaFakeKeyForUnitTests0000000000000000",
        database_url="postgresql://u:p@localhost:5432/vayufit",
        upstash_redis_rest_url="https://example.upstash.io",
        upstash_redis_rest_token="redis",
        qstash_token="qstash",
        qstash_current_signing_key="c" * 32,
        qstash_next_signing_key="n" * 32,
        app_url="https://vayufit.example.com",
        encryption_key=Fernet.generate_key().decode(),
        internal_api_secret="i" * 24,
    )
    rt = AppRuntime(
        settings=cfg,
        db=None,
        redis=None,
        event_log=None,
        queue=None,
        token_store=None,
        telegram=None,
        worker_deps=None,
        worker_url=f"{cfg.app_url}/api/worker",
    )
    wsgi = create_app(rt)

    def _req(method: str, path: str, query: str = "", body: bytes = b""):
        captured: dict = {}

        def start_response(status: str, headers: list) -> None:
            captured["status"] = status
            captured["headers"] = dict(headers)

        chunks = wsgi(
            {
                "REQUEST_METHOD": method,
                "PATH_INFO": path,
                "QUERY_STRING": query,
                "CONTENT_LENGTH": str(len(body)),
                "wsgi.input": io.BytesIO(body),
            },
            start_response,
        )
        return captured["status"], captured["headers"], b"".join(chunks)

    st, hdrs, body = _req("GET", "/dashboard")
    assert st.startswith("200")
    assert "text/html" in hdrs["Content-Type"]
    assert b"VayuFit" in body

    st, hdrs, _ = _req("GET", "/dashboard/static/app.js")
    assert st.startswith("200")
    assert "javascript" in hdrs["Content-Type"]

    st, _, body = _req("GET", "/api/dashboard/overview", query="range=30d&demo=1")
    assert st.startswith("200")
    assert json.loads(body)["demo"] is True

    st, _, body = _req("GET", "/api/dashboard/activities", query="demo=1&limit=5")
    assert st.startswith("200")
    first_id = json.loads(body)["items"][0]["id"]

    st, _, body = _req("GET", f"/api/dashboard/activities/{first_id}", query="demo=1")
    assert st.startswith("200")
    assert json.loads(body)["id"] == first_id

    st, hdrs, body = _req("GET", "/api/dashboard/export.csv", query="demo=1")
    assert st.startswith("200")
    assert "text/csv" in hdrs["Content-Type"]
    assert b"Distance (km)" in body

    st, _, body = _req("GET", "/api/dashboard/ai-insights", query="demo=1")
    assert st.startswith("200")
    assert "recommended_workout_title" in json.loads(body)

    st, _, body = _req(
        "POST",
        "/api/dashboard/goals",
        query="demo=1",
        body=json.dumps({"weekly_distance_goal_km": 50, "race_name": "City 10K"}).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["weekly_distance_goal_km"] == 50.0

    # Weekly workout plan GET / POST
    st, _, body = _req("GET", "/api/dashboard/plan", query="demo=1")
    assert st.startswith("200")
    days = json.loads(body)["days"]
    assert len(days) == 7

    days[0]["title"] = "Heavy Chest & Back"
    st, _, body = _req(
        "POST",
        "/api/dashboard/plan",
        query="demo=1",
        body=json.dumps({"days": days}).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["days"][0]["title"] == "Heavy Chest & Back"

    # Log Workout POST (strength paste + endurance run)
    st, _, body = _req(
        "POST",
        "/api/dashboard/workouts",
        query="demo=1",
        body=json.dumps(
            {
                "kind": "strength",
                "title": "Test Push",
                "date": date.today().isoformat(),
                "description": "Bench Press (Barbell)\nSet 1: 80 kg x 8\nSet 2: 80 kg x 6",
            }
        ).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["total_volume_kg"] == 1120.0

    st, _, body = _req(
        "POST",
        "/api/dashboard/workouts",
        query="demo=1",
        body=json.dumps(
            {
                "kind": "endurance",
                "sport_type": "Run",
                "title": "Tempo Test",
                "date": date.today().isoformat(),
                "distance_km": 8.0,
                "duration_min": 42,
                "avg_hr": 156,
            }
        ).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["sport_type"] == "Run"

    # Invalid strength input returns 400 cleanly
    st, _, _ = _req(
        "POST",
        "/api/dashboard/workouts",
        query="demo=1",
        body=json.dumps({"kind": "strength", "title": "Bad", "description": "just notes"}).encode(),
    )
    assert st.startswith("400")

    # AI Coach chat POST (valid + empty validation)
    st, _, body = _req(
        "POST",
        "/api/dashboard/chat",
        query="demo=1",
        body=json.dumps({"message": "How is my week going?", "history": []}).encode(),
    )
    assert st.startswith("200")
    chat_data = json.loads(body)
    assert "reply" in chat_data and len(chat_data["reply"]) > 10

    st, _, _ = _req(
        "POST",
        "/api/dashboard/chat",
        query="demo=1",
        body=json.dumps({"message": "   "}).encode(),
    )
    assert st.startswith("400")

    # Inline charts inside AI Coach chat
    st, _, body = _req(
        "POST",
        "/api/dashboard/chat",
        query="demo=1",
        body=json.dumps({"message": "Show my HR zones", "history": []}).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["chart"]["type"] == "doughnut"

    st, _, body = _req(
        "POST",
        "/api/dashboard/chat",
        query="demo=1",
        body=json.dumps({"message": "Chart my bench press progress", "history": []}).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["chart"]["type"] == "line"

    st, _, body = _req(
        "POST",
        "/api/dashboard/chat",
        query="demo=1",
        body=json.dumps({"message": "Show my muscle balance", "history": []}).encode(),
    )
    assert st.startswith("200")
    assert json.loads(body)["chart"]["type"] == "bar"

    # Strength Analytics endpoint
    st, _, body = _req("GET", "/api/dashboard/strength", query="range=90d&demo=1")
    assert st.startswith("200")
    str_data = json.loads(body)
    assert str_data["total_volume_kg"] > 0
    assert len(str_data["muscle_volumes"]) > 0
    assert len(str_data["exercises"]) > 0

    # GPX upload endpoint
    sample_gpx = """<?xml version="1.0" encoding="UTF-8"?>
    <gpx version="1.1" xmlns="http://www.topografix.com/GPX/1/1">
      <trk><name>Park Loop Test</name><trkseg>
        <trkpt lat="12.9716" lon="77.5946"><ele>900</ele><time>2026-12-20T06:00:00Z</time><extensions><hr>140</hr></extensions></trkpt>
        <trkpt lat="12.9766" lon="77.5946"><ele>912</ele><time>2026-12-20T06:03:00Z</time><extensions><hr>150</hr></extensions></trkpt>
        <trkpt lat="12.9816" lon="77.5946"><ele>920</ele><time>2026-12-20T06:06:00Z</time><extensions><hr>158</hr></extensions></trkpt>
      </trkseg></trk>
    </gpx>"""
    st, _, body = _req(
        "POST",
        "/api/dashboard/gpx",
        query="demo=1",
        body=json.dumps({"gpx_xml": sample_gpx, "sport_type": "Run"}).encode(),
    )
    assert st.startswith("200")
    gpx_res = json.loads(body)
    assert gpx_res["title"] == "Park Loop Test"
    assert gpx_res["gps_points"] == 3
    assert gpx_res["distance_km"] > 1.0
    assert gpx_res["elevation_gain_m"] == 20.0
    assert gpx_res["splits"] == 1


def test_gpx_parser_rejects_bad_input() -> None:
    import pytest

    with pytest.raises(ValueError, match="Invalid GPX XML"):
        parse_gpx("<gpx><broken")
    with pytest.raises(ValueError, match="at least 2 trackpoints"):
        parse_gpx('<gpx><trk><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>')
