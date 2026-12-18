"""Pure-Python strength analytics engine (zero LLM, zero database calls)."""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime

from app.metrics.muscle_mapping import (
    LOWER_GROUPS,
    PULL_GROUPS,
    PUSH_GROUPS,
    UPPER_GROUPS,
    muscle_groups_for,
    normalize_exercise_name,
)
from app.models.enums import RecordType, RepRange, SetType
from app.models.history import ExerciseBests, PreviousOccurrence, SessionBests
from app.models.parsed import RawParsedSet, RawParsedWorkout
from app.models.workout import (
    ExerciseComparison,
    ExercisePerformance,
    MuscleGroupVolume,
    PersonalRecord,
    SetRecord,
    StrengthWorkoutContext,
)

SESSION_PR_KEY = "__session__"
E1RM_DISAGREEMENT_THRESHOLD = 0.05
MAX_RELIABLE_REPS = 12
FATIGUE_ALERT_PCT = 25.0

_UNILATERAL_RE = re.compile(r"\b(single|one)[-\s]*(arm|leg|hand)\b|\bunilateral\b", re.IGNORECASE)
_DUMBBELL_RE = re.compile(r"\bdumbbell\b", re.IGNORECASE)

MuscleResolver = Callable[[str], tuple[dict[str, float], bool]]


def is_bilateral_dumbbell(exercise_name: str) -> bool:
    """True when Hevy logs per-hand weight for a two-handed dumbbell exercise."""
    return bool(_DUMBBELL_RE.search(exercise_name)) and not bool(_UNILATERAL_RE.search(exercise_name))


def epley_e1rm(weight_kg: float, reps: int) -> float | None:
    if weight_kg <= 0 or reps <= 0 or reps > MAX_RELIABLE_REPS:
        return None
    if reps == 1:
        return weight_kg
    return weight_kg * (1.0 + reps / 30.0)


def brzycki_e1rm(weight_kg: float, reps: int) -> float | None:
    if weight_kg <= 0 or reps <= 0 or reps > MAX_RELIABLE_REPS:
        return None
    if reps == 1:
        return weight_kg
    return weight_kg * 36.0 / (37.0 - reps)


def classify_rep_range(reps: int) -> RepRange:
    if reps <= 5:
        return RepRange.STRENGTH
    if reps <= 12:
        return RepRange.HYPERTROPHY
    return RepRange.ENDURANCE


def build_set_record(raw: RawParsedSet, set_index: int) -> SetRecord:
    epley = epley_e1rm(raw.weight_kg, raw.reps)
    brzycki = brzycki_e1rm(raw.weight_kg, raw.reps)
    disagreement = False
    if epley is not None and brzycki is not None and max(epley, brzycki) > 0:
        disagreement = abs(epley - brzycki) / max(epley, brzycki) > E1RM_DISAGREEMENT_THRESHOLD

    return SetRecord(
        set_index=set_index,
        weight_kg=raw.weight_kg,
        reps=raw.reps,
        set_type=raw.set_type,
        e1rm_epley_kg=round(epley, 2) if epley is not None else None,
        e1rm_brzycki_kg=round(brzycki, 2) if brzycki is not None else None,
        e1rm_disagreement=disagreement,
        rep_range=classify_rep_range(raw.reps) if raw.reps > 0 else None,
    )


def working_sets(sets: list[SetRecord]) -> list[SetRecord]:
    return [s for s in sets if s.set_type != SetType.WARMUP]


def compute_volume_kg(sets: list[SetRecord], *, bilateral_dumbbell: bool = False) -> float:
    multiplier = 2.0 if bilateral_dumbbell else 1.0
    return sum(s.weight_kg * s.reps * multiplier for s in working_sets(sets))


def compute_fatigue_dropoff_pct(sets: list[SetRecord]) -> float | None:
    """Rep drop-off percentage from first to last working set when load stays constant."""
    work = working_sets(sets)
    if len(work) < 2:
        return None
    if len({round(s.weight_kg, 2) for s in work}) != 1:
        return None
    first_reps, last_reps = work[0].reps, work[-1].reps
    if first_reps <= 0:
        return None
    return round((first_reps - last_reps) / first_reps * 100.0, 2)


def fatigue_flag(dropoff_pct: float | None) -> str | None:
    if dropoff_pct is not None and dropoff_pct > FATIGUE_ALERT_PCT:
        return f"High fatigue drop-off ({dropoff_pct:.0f}%)"
    return None


def best_e1rm(sets: list[SetRecord]) -> float | None:
    values = [s.e1rm_epley_kg for s in working_sets(sets) if s.e1rm_epley_kg is not None]
    return max(values) if values else None


def top_set_weight(sets: list[SetRecord]) -> float:
    work = working_sets(sets)
    return max((s.weight_kg for s in work), default=0.0)


def _pct_delta(current: float, previous: float) -> float:
    if previous <= 0:
        return 0.0
    return round((current - previous) / previous * 100.0, 2)


def _matched_load_note(current: list[SetRecord], previous: list[SetRecord]) -> str | None:
    curr_map: dict[float, int] = {}
    prev_map: dict[float, int] = {}
    for s in working_sets(current):
        key = round(s.weight_kg, 2)
        curr_map[key] = max(curr_map.get(key, 0), s.reps)
    for s in working_sets(previous):
        key = round(s.weight_kg, 2)
        prev_map[key] = max(prev_map.get(key, 0), s.reps)

    shared = sorted(set(curr_map) & set(prev_map), reverse=True)
    if not shared:
        return None
    w = shared[0]
    return f"last time: {w:g}kg x {prev_map[w]}, today: {w:g}kg x {curr_map[w]}"


def compute_comparison(
    current_sets: list[SetRecord],
    previous: PreviousOccurrence,
    current_date: datetime,
    *,
    bilateral_dumbbell: bool = False,
) -> ExerciseComparison:
    prev_records = [build_set_record(r, i) for i, r in enumerate(previous.sets)]

    curr_top = top_set_weight(current_sets)
    prev_top = top_set_weight(prev_records)
    curr_e1rm = best_e1rm(current_sets) or 0.0
    prev_e1rm = best_e1rm(prev_records) or 0.0
    curr_vol = compute_volume_kg(current_sets, bilateral_dumbbell=bilateral_dumbbell)
    prev_vol = compute_volume_kg(prev_records, bilateral_dumbbell=bilateral_dumbbell)

    d_top = round(curr_top - prev_top, 2)
    d_e1rm = round(curr_e1rm - prev_e1rm, 2)
    d_vol = round(curr_vol - prev_vol, 2)
    days = max(0, (current_date - previous.date).days)

    return ExerciseComparison(
        previous_date=previous.date,
        days_since_last=days,
        delta_top_set_weight_kg=d_top,
        delta_top_set_weight_pct=_pct_delta(curr_top, prev_top),
        delta_best_e1rm_kg=d_e1rm,
        delta_best_e1rm_pct=_pct_delta(curr_e1rm, prev_e1rm),
        delta_volume_kg=d_vol,
        delta_volume_pct=_pct_delta(curr_vol, prev_vol),
        matched_load_note=_matched_load_note(current_sets, prev_records),
        progressive_overload=(d_e1rm > 0) or (d_vol > 0) or (d_top > 0),
    )


def detect_prs(
    exercise_name: str,
    sets: list[SetRecord],
    bests: ExerciseBests,
    achieved_at: datetime,
    *,
    bilateral_dumbbell: bool = False,
) -> list[PersonalRecord]:
    work = working_sets(sets)
    if not work:
        return []

    prs: list[PersonalRecord] = []
    top_w = top_set_weight(work)
    if bests.heaviest_weight_kg is not None and top_w > bests.heaviest_weight_kg:
        prs.append(
            PersonalRecord(
                exercise_name=exercise_name,
                record_type=RecordType.HEAVIEST_WEIGHT,
                value=top_w,
                achieved_at=achieved_at,
            )
        )

    cur_e1rm = best_e1rm(work)
    if cur_e1rm is not None and bests.best_e1rm_kg is not None and cur_e1rm > bests.best_e1rm_kg:
        prs.append(
            PersonalRecord(
                exercise_name=exercise_name,
                record_type=RecordType.BEST_E1RM,
                value=cur_e1rm,
                achieved_at=achieved_at,
            )
        )

    ex_vol = compute_volume_kg(work, bilateral_dumbbell=bilateral_dumbbell)
    if bests.highest_exercise_volume_kg is not None and ex_vol > bests.highest_exercise_volume_kg:
        prs.append(
            PersonalRecord(
                exercise_name=exercise_name,
                record_type=RecordType.HIGHEST_EXERCISE_VOLUME,
                value=round(ex_vol, 2),
                achieved_at=achieved_at,
            )
        )

    reported_rep_pr = False
    for s in work:
        prev_reps = bests.max_reps_at_weight.get(round(s.weight_kg, 2))
        if prev_reps is not None and s.reps > prev_reps and not reported_rep_pr:
            prs.append(
                PersonalRecord(
                    exercise_name=exercise_name,
                    record_type=RecordType.MOST_REPS_AT_WEIGHT,
                    value=float(s.reps),
                    achieved_at=achieved_at,
                )
            )
            reported_rep_pr = True

    return prs


def detect_session_pr(
    total_volume_kg: float,
    bests: SessionBests,
    achieved_at: datetime,
) -> PersonalRecord | None:
    if bests.highest_session_volume_kg is None:
        return None
    if total_volume_kg > bests.highest_session_volume_kg:
        return PersonalRecord(
            exercise_name=SESSION_PR_KEY,
            record_type=RecordType.HIGHEST_SESSION_VOLUME,
            value=round(total_volume_kg, 2),
            achieved_at=achieved_at,
        )
    return None


def build_exercise_performance(
    exercise_name: str,
    raw_sets: list[RawParsedSet],
    *,
    current_date: datetime,
    previous: PreviousOccurrence | None = None,
) -> ExercisePerformance:
    records = [build_set_record(r, i) for i, r in enumerate(raw_sets)]
    work = working_sets(records)
    bilateral = is_bilateral_dumbbell(exercise_name)
    comparison = (
        compute_comparison(records, previous, current_date, bilateral_dumbbell=bilateral)
        if previous
        else None
    )

    return ExercisePerformance(
        exercise_name=exercise_name,
        exercise_template_key=normalize_exercise_name(exercise_name),
        sets=records,
        working_set_count=len(work),
        total_reps=sum(s.reps for s in work),
        volume_kg=round(compute_volume_kg(records, bilateral_dumbbell=bilateral), 2),
        top_set_weight_kg=top_set_weight(records),
        best_e1rm_kg=best_e1rm(records),
        fatigue_dropoff_pct=compute_fatigue_dropoff_pct(records),
        comparison=comparison,
    )


def compute_muscle_group_volumes(
    exercises: list[ExercisePerformance],
    resolver: MuscleResolver | None = None,
) -> tuple[list[MuscleGroupVolume], list[str]]:
    lookup = resolver or muscle_groups_for
    totals: dict[str, tuple[float, float]] = {}
    warnings: list[str] = []

    for ex in exercises:
        weights, found = lookup(ex.exercise_name)
        if not found:
            warnings.append(f"Unmapped exercise '{ex.exercise_name}' — excluded from muscle-group volume.")
            continue
        for group, weight in weights.items():
            vol, sets_w = totals.get(group, (0.0, 0.0))
            totals[group] = (vol + ex.volume_kg * weight, sets_w + ex.working_set_count * weight)

    volumes = [
        MuscleGroupVolume(
            muscle_group=group,
            volume_kg=round(vol, 2),
            working_sets=round(sets_w, 2),
        )
        for group, (vol, sets_w) in sorted(totals.items(), key=lambda item: item[1][0], reverse=True)
    ]
    return volumes, warnings


def compute_push_pull_ratio(muscle_volumes: list[MuscleGroupVolume]) -> float | None:
    push = sum(m.volume_kg for m in muscle_volumes if m.muscle_group in PUSH_GROUPS)
    pull = sum(m.volume_kg for m in muscle_volumes if m.muscle_group in PULL_GROUPS)
    if pull <= 0 or push <= 0:
        return None
    return round(push / pull, 2)


def compute_upper_lower_ratio(muscle_volumes: list[MuscleGroupVolume]) -> float | None:
    upper = sum(m.volume_kg for m in muscle_volumes if m.muscle_group in UPPER_GROUPS)
    lower = sum(m.volume_kg for m in muscle_volumes if m.muscle_group in LOWER_GROUPS)
    if lower <= 0 or upper <= 0:
        return None
    return round(upper / lower, 2)


def build_strength_workout_context(
    parsed: RawParsedWorkout,
    *,
    strava_activity_id: int,
    start_time: datetime,
    duration_s: int,
    previous_occurrences: dict[str, PreviousOccurrence],
    exercise_bests: dict[str, ExerciseBests],
    session_bests: SessionBests,
    resolver: MuscleResolver | None = None,
) -> StrengthWorkoutContext:
    performances: list[ExercisePerformance] = []
    all_prs: list[PersonalRecord] = []

    for ex in parsed.exercises:
        key = normalize_exercise_name(ex.exercise_name)
        perf = build_exercise_performance(
            ex.exercise_name,
            ex.sets,
            current_date=start_time,
            previous=previous_occurrences.get(key),
        )
        performances.append(perf)

        bests = exercise_bests.get(key)
        if bests is not None:
            all_prs.extend(
                detect_prs(
                    ex.exercise_name,
                    perf.sets,
                    bests,
                    start_time,
                    bilateral_dumbbell=is_bilateral_dumbbell(ex.exercise_name),
                )
            )

    total_vol = round(sum(p.volume_kg for p in performances), 2)
    total_sets = sum(p.working_set_count for p in performances)
    total_reps = sum(p.total_reps for p in performances)
    density = round(total_vol / (duration_s / 60.0), 2) if duration_s > 0 else 0.0

    session_pr = detect_session_pr(total_vol, session_bests, start_time)
    if session_pr is not None:
        all_prs.append(session_pr)

    muscle_volumes, map_warnings = compute_muscle_group_volumes(performances, resolver=resolver)

    return StrengthWorkoutContext(
        strava_activity_id=strava_activity_id,
        title=parsed.title,
        start_time=start_time,
        duration_s=duration_s,
        exercises=performances,
        total_volume_kg=total_vol,
        working_set_count=total_sets,
        total_reps=total_reps,
        density_kg_per_min=density,
        push_pull_ratio=compute_push_pull_ratio(muscle_volumes),
        upper_lower_ratio=compute_upper_lower_ratio(muscle_volumes),
        avg_rpe=None,
        avg_rest_seconds=None,
        volume_by_muscle_group=muscle_volumes,
        personal_records=all_prs,
        parser_warnings=[*parsed.parser_warnings, *map_warnings],
    )
