from __future__ import annotations

from datetime import UTC, date, datetime
from io import BytesIO

from app.charts import cross
from app.charts import endurance as ec
from app.charts import strength as sc
from app.metrics.endurance import zone_boundaries_from_hrmax
from app.models.streams import StreamSample
from app.models.workout import MuscleGroupVolume, SetRecord, SplitRecord, ZoneTime
from app.render.telegram import (
    chunk_html,
    markdown_to_telegram_html,
    render_message,
    sanitize_telegram_html,
    strip_all_tags,
)

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def _assert_png(buf: BytesIO) -> None:
    buf.seek(0)
    data = buf.read()
    assert data.startswith(PNG_MAGIC)
    assert len(data) > 500


def test_telegram_renderer_escapes_sanitizes_balances_and_chunks() -> None:
    html = markdown_to_telegram_html("**Hello** <script>alert(1)</script> & *world*\n- item `x`")
    assert "<b>Hello</b>" in html
    assert "&lt;script&gt;" in html
    assert "&amp;" in html
    assert "• item <code>x</code>" in html

    cleaned = sanitize_telegram_html("<b>unclosed <div>text</div> <i>nested</b>")
    assert "<div" not in cleaned
    assert "</b>" in cleaned
    assert "</i>" in cleaned

    long_md = "<b>" + ("word " * 120) + "</b>"
    chunks = chunk_html(long_md, limit=120)
    assert len(chunks) > 1
    assert all(len(c) <= 120 for c in chunks)
    assert all(c.count("<b>") == c.count("</b>") for c in chunks)

    assert strip_all_tags("<b>hi</b> <code>x</code>") == "hi x"
    assert render_message("**VayuFit** ready") == ["<b>VayuFit</b> ready"]


def test_all_24_chart_presets_produce_valid_png() -> None:
    now = datetime(2026, 7, 26, tzinfo=UTC)
    today = date(2026, 7, 26)
    samples = [
        StreamSample(time_s=0, heartrate=135, distance_m=0, velocity_ms=2.8, altitude_m=10),
        StreamSample(time_s=300, heartrate=150, distance_m=1000, velocity_ms=3.1, altitude_m=25),
        StreamSample(time_s=600, heartrate=162, distance_m=2000, velocity_ms=3.0, altitude_m=18),
    ]
    zones = [
        ZoneTime(zone="Z1 Recovery", seconds=120, pct_of_moving_time=20),
        ZoneTime(zone="Z2 Aerobic", seconds=300, pct_of_moving_time=50),
        ZoneTime(zone="Z3 Tempo", seconds=180, pct_of_moving_time=30),
    ]
    splits = [
        SplitRecord(split_index=1, distance_m=1000, time_s=320, pace_s_per_km=320, avg_hr=145),
        SplitRecord(split_index=2, distance_m=1000, time_s=315, pace_s_per_km=315, avg_hr=152),
    ]

    charts = [
        # 12 strength presets
        sc.s01_volume_by_muscle([MuscleGroupVolume(muscle_group="chest", volume_kg=2400, working_sets=8)]),
        sc.s02_volume_trend([(now, 4000.0), (now, 4500.0)]),
        sc.s03_e1rm_trend("Bench Press", [(now, 90.0), (now, 95.0)]),
        sc.s04_set_breakdown("Bench Press", [SetRecord(set_index=0, weight_kg=80, reps=8)]),
        sc.s05_session_vs_last({"chest": 2200}, {"chest": 2000}),
        sc.s06_weekly_sets_vs_target({"chest": 12, "back": 14}),
        sc.s07_rep_range_mix({"strength": 4, "hypertrophy": 8}),
        sc.s08_pr_timeline([(now, "Bench Press", 85.0)]),
        sc.s09_load_reps_scatter([(80.0, 8), (85.0, 5)], "Bench Press"),
        sc.s10_muscle_balance_radar({"chest": 10, "back": 12, "quads": 8}),
        sc.s11_intensity_distribution([70.0, 75.0, 82.0, 90.0]),
        sc.s12_frequency_heatmap([today]),
        # 10 endurance presets
        ec.e01_hr_zone_distribution(zones),
        ec.e02_hr_over_time_zoned(samples, zone_boundaries_from_hrmax(190)),
        ec.e03_pace_hr_dual(samples),
        ec.e04_splits_bar(splits),
        ec.e05_decoupling(1.25, 1.18),
        ec.e06_run_overlay([(0, 5.2), (1, 5.1)], [(0, 5.4), (1, 5.3)], "Today", "Last", "min/km"),
        ec.e07_weekly_volume_zones({"W1": {"Z2 Aerobic": 120, "Z3 Tempo": 30}}),
        ec.e08_zone_mix_28d(80.0, 20.0),
        ec.e09_cadence_over_time([(0, 174), (10, 178)]),
        ec.e10_elevation_hr(samples),
        # 2 cross presets
        cross.x01_training_load_acwr([(today, 25000)], [(today, 22000)]),
        cross.x02_consistency_calendar([(today, "WeightTraining"), (today, "Run")]),
    ]
    assert len(charts) == 24
    for buf in charts:
        _assert_png(buf)
