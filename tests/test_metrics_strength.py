from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.metrics.strength import (
    brzycki_e1rm,
    build_exercise_performance,
    build_strength_workout_context,
    compute_fatigue_dropoff_pct,
    compute_push_pull_ratio,
    compute_volume_kg,
    detect_prs,
    epley_e1rm,
    is_bilateral_dumbbell,
)
from app.models.enums import RecordType, SetType
from app.models.history import ExerciseBests, PreviousOccurrence, SessionBests
from app.models.parsed import RawParsedExercise, RawParsedSet, RawParsedWorkout
from app.models.workout import MuscleGroupVolume, SetRecord


def test_bilateral_dumbbell_volume_multiplier_excludes_single_arm() -> None:
    assert is_bilateral_dumbbell("Shoulder Press (Dumbbell)") is True
    assert is_bilateral_dumbbell("Single Arm Row (Dumbbell)") is False
    assert is_bilateral_dumbbell("Bench Press (Barbell)") is False

    sets = [SetRecord(set_index=0, weight_kg=30.0, reps=10)]
    assert compute_volume_kg(sets, bilateral_dumbbell=True) == 600.0
    assert compute_volume_kg(sets, bilateral_dumbbell=False) == 300.0


def test_e1rm_and_fatigue_dropoff() -> None:
    assert epley_e1rm(100.0, 1) == 100.0
    assert abs((epley_e1rm(100.0, 10) or 0) - 133.33) < 0.05
    assert abs((brzycki_e1rm(100.0, 10) or 0) - 133.33) < 0.05
    assert epley_e1rm(100.0, 15) is None

    sets = [
        SetRecord(set_index=0, weight_kg=80.0, reps=10),
        SetRecord(set_index=1, weight_kg=80.0, reps=7),
    ]
    assert compute_fatigue_dropoff_pct(sets) == 30.0


def test_pr_detection_comparison_and_ratios() -> None:
    now = datetime(2026, 7, 26, 12, 0, tzinfo=UTC)
    prev = PreviousOccurrence(
        date=now - timedelta(days=4),
        sets=[RawParsedSet(weight_kg=80.0, reps=8)],
    )
    perf = build_exercise_performance(
        "Bench Press (Barbell)",
        [
            RawParsedSet(weight_kg=60.0, reps=10, set_type=SetType.WARMUP),
            RawParsedSet(weight_kg=85.0, reps=8),
        ],
        current_date=now,
        previous=prev,
    )
    assert perf.working_set_count == 1
    assert perf.comparison is not None
    assert perf.comparison.progressive_overload is True

    prs = detect_prs(
        "Bench Press (Barbell)",
        perf.sets,
        ExerciseBests(heaviest_weight_kg=80.0, best_e1rm_kg=100.0, highest_exercise_volume_kg=600.0),
        now,
    )
    assert {p.record_type for p in prs} == {
        RecordType.HEAVIEST_WEIGHT,
        RecordType.BEST_E1RM,
        RecordType.HIGHEST_EXERCISE_VOLUME,
    }

    ratio = compute_push_pull_ratio(
        [
            MuscleGroupVolume(muscle_group="chest", volume_kg=1200, working_sets=4),
            MuscleGroupVolume(muscle_group="back", volume_kg=1000, working_sets=4),
        ]
    )
    assert ratio == 1.2


def test_build_strength_workout_context_end_to_end() -> None:
    now = datetime(2026, 7, 26, 12, 0, tzinfo=UTC)
    parsed = RawParsedWorkout(
        title="Push",
        exercises=[
            RawParsedExercise(
                exercise_name="Shoulder Press (Dumbbell)",
                sets=[RawParsedSet(weight_kg=25.0, reps=10)],
            )
        ],
    )
    ctx = build_strength_workout_context(
        parsed,
        strava_activity_id=123,
        start_time=now,
        duration_s=3000,
        previous_occurrences={},
        exercise_bests={},
        session_bests=SessionBests(highest_session_volume_kg=400.0),
    )
    assert ctx.total_volume_kg == 500.0  # bilateral dumbbell doubled
    assert ctx.density_kg_per_min == 10.0
    assert any(p.record_type == RecordType.HIGHEST_SESSION_VOLUME for p in ctx.personal_records)
