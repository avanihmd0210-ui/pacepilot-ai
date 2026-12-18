from __future__ import annotations

from app.metrics.endurance import (
    acwr_flag,
    cadence_spm,
    classify_run,
    compute_acwr,
    compute_decoupling_pct,
    compute_time_in_zone,
    compute_trimp,
    resolve_zone_boundaries,
    splits_from_stream,
)
from app.models.enums import RunClassification
from app.models.streams import LapRecord, StreamSample


def test_time_in_zone_is_dt_weighted_not_sample_counted() -> None:
    boundaries, source, warnings = resolve_zone_boundaries(max_hr=190, lthr=170)
    assert source == "lthr"
    assert warnings == []

    # 3 samples spaced 1s apart in Z2 (148 bpm), then 1 sample spaced 60s later in Z4 (165 bpm).
    samples = [
        StreamSample(time_s=0, heartrate=148, moving=True),
        StreamSample(time_s=1, heartrate=148, moving=True),
        StreamSample(time_s=2, heartrate=148, moving=True),
        StreamSample(time_s=62, heartrate=165, moving=True),
    ]
    zones = {z.zone: z.seconds for z in compute_time_in_zone(samples, boundaries)}
    assert zones["Z2 Aerobic"] == 2.0
    assert zones["Z4 Threshold"] == 60.0


def test_decoupling_trimp_acwr_cadence_and_splits() -> None:
    samples = [
        StreamSample(time_s=0, distance_m=0, heartrate=140, velocity_ms=3.0),
        StreamSample(time_s=300, distance_m=900, heartrate=140, velocity_ms=3.0),
        StreamSample(time_s=600, distance_m=1800, heartrate=140, velocity_ms=3.0),
        StreamSample(time_s=900, distance_m=2700, heartrate=155, velocity_ms=3.0),
        StreamSample(time_s=1200, distance_m=3600, heartrate=155, velocity_ms=3.0),
    ]
    decoupling = compute_decoupling_pct(samples)
    assert decoupling is not None and decoupling > 0

    splits = splits_from_stream(samples, split_distance_m=1000.0)
    assert len(splits) >= 2
    assert cadence_spm(88.0) == 176.0
    assert compute_trimp(40.0, 150.0, 50, 190) is not None

    acwr = compute_acwr(acute_7d_load=30000, chronic_28d_load=100000)
    assert acwr == 1.2
    assert "Sweet spot" in (acwr_flag(acwr) or "")


def test_classify_run_variants() -> None:
    cls_easy, _, _ = classify_run(
        moving_time_s=1800,
        distance_m=5000,
        zone_pcts={"Z1 Recovery": 30, "Z2 Aerobic": 60, "Z3 Tempo": 10},
        longest_z4plus_block_s=0,
        longest_z3_block_s=0,
        laps=[],
        split_paces_s_per_km=[360, 360],
        median_28d_distance_m=6000,
        workout_type=None,
        is_best_effort_pr=False,
    )
    assert cls_easy == RunClassification.EASY_RECOVERY

    interval_laps = [
        LapRecord(lap_index=0, distance_m=400, moving_time_s=90, average_speed_ms=4.4),
        LapRecord(lap_index=1, distance_m=200, moving_time_s=90, average_speed_ms=2.2),
        LapRecord(lap_index=2, distance_m=400, moving_time_s=90, average_speed_ms=4.4),
        LapRecord(lap_index=3, distance_m=200, moving_time_s=90, average_speed_ms=2.2),
        LapRecord(lap_index=4, distance_m=400, moving_time_s=90, average_speed_ms=4.4),
    ]
    cls_int, _, _ = classify_run(
        moving_time_s=1200,
        distance_m=3000,
        zone_pcts={},
        longest_z4plus_block_s=0,
        longest_z3_block_s=0,
        laps=interval_laps,
        split_paces_s_per_km=[],
        median_28d_distance_m=None,
        workout_type=None,
        is_best_effort_pr=False,
    )
    assert cls_int == RunClassification.INTERVALS
