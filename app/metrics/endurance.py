"""Pure-Python endurance analytics engine (zero LLM, zero database calls).

All heart-rate zone durations are strictly Δt-weighted between consecutive
timestamps (never raw sample counts) to stay accurate on irregularly sampled
Strava streams.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import dataclass

from app.models.enums import RunClassification
from app.models.streams import LapRecord, StreamSample
from app.models.workout import LoadContext, SplitRecord, ZoneTime

_ZONE_NAMES = ("Z1 Recovery", "Z2 Aerobic", "Z3 Tempo", "Z4 Threshold", "Z5 VO2max")


@dataclass(frozen=True)
class ZoneBoundary:
    name: str
    low: float
    high: float


def zone_boundaries_from_hrmax(max_hr: float) -> list[ZoneBoundary]:
    pcts = ((0.50, 0.60), (0.60, 0.70), (0.70, 0.80), (0.80, 0.90), (0.90, 1.05))
    return [ZoneBoundary(name=n, low=max_hr * lo, high=max_hr * hi) for n, (lo, hi) in zip(_ZONE_NAMES, pcts, strict=True)]


def zone_boundaries_from_lthr(lthr: float) -> list[ZoneBoundary]:
    pcts = ((0.0, 0.85), (0.85, 0.89), (0.89, 0.94), (0.94, 0.99), (0.99, 1.25))
    return [ZoneBoundary(name=n, low=lthr * lo, high=lthr * hi) for n, (lo, hi) in zip(_ZONE_NAMES, pcts, strict=True)]


def resolve_zone_boundaries(
    max_hr: int | None,
    lthr: int | None,
) -> tuple[list[ZoneBoundary], str, list[str]]:
    """Priority: LTHR -> MAX_HR -> conservative default (HRmax=190 with warning)."""
    warnings: list[str] = []
    if lthr and lthr > 0:
        return zone_boundaries_from_lthr(float(lthr)), "lthr", warnings
    if max_hr and max_hr > 0:
        return zone_boundaries_from_hrmax(float(max_hr)), "max_hr", warnings
    warnings.append("Neither LTHR nor MAX_HR configured; using default HRmax=190 bpm estimate.")
    return zone_boundaries_from_hrmax(190.0), "estimate", warnings


def classify_zone(hr: float, boundaries: list[ZoneBoundary]) -> str:
    for b in boundaries:
        if hr < b.high:
            return b.name
    return boundaries[-1].name


def compute_time_in_zone(samples: list[StreamSample], boundaries: list[ZoneBoundary]) -> list[ZoneTime]:
    """Accumulate Δt seconds in each HR zone across moving samples."""
    totals: dict[str, float] = {b.name: 0.0 for b in boundaries}
    total_moving_s = 0.0

    for i in range(1, len(samples)):
        prev, curr = samples[i - 1], samples[i]
        dt = curr.time_s - prev.time_s
        if dt <= 0 or not curr.moving or curr.heartrate is None:
            continue
        zone = classify_zone(curr.heartrate, boundaries)
        totals[zone] += dt
        total_moving_s += dt

    return [
        ZoneTime(
            zone=b.name,
            seconds=round(totals[b.name], 1),
            pct_of_moving_time=round(totals[b.name] / total_moving_s * 100.0, 2) if total_moving_s > 0 else 0.0,
        )
        for b in boundaries
    ]


def longest_continuous_block_s(
    samples: list[StreamSample],
    boundaries: list[ZoneBoundary],
    zones: set[str],
) -> float:
    best = 0.0
    streak = 0.0
    for i in range(1, len(samples)):
        prev, curr = samples[i - 1], samples[i]
        dt = curr.time_s - prev.time_s
        if dt <= 0 or not curr.moving or curr.heartrate is None:
            streak = 0.0
            continue
        if classify_zone(curr.heartrate, boundaries) in zones:
            streak += dt
            best = max(best, streak)
        else:
            streak = 0.0
    return round(best, 1)


def efficiency_factor(distance_m: float, moving_time_s: float, avg_hr: float | None) -> float | None:
    if distance_m <= 0 or moving_time_s <= 0 or not avg_hr or avg_hr <= 0:
        return None
    speed_m_per_min = distance_m / (moving_time_s / 60.0)
    return round(speed_m_per_min / avg_hr, 4)


def _segment_ef(segment: list[StreamSample]) -> float | None:
    total_s = 0.0
    total_dist = 0.0
    hr_weighted = 0.0
    hr_time = 0.0
    for i in range(1, len(segment)):
        prev, curr = segment[i - 1], segment[i]
        dt = curr.time_s - prev.time_s
        if dt <= 0 or not curr.moving:
            continue
        total_s += dt
        if prev.distance_m is not None and curr.distance_m is not None:
            total_dist += max(0.0, curr.distance_m - prev.distance_m)
        elif curr.velocity_ms is not None:
            total_dist += max(0.0, curr.velocity_ms) * dt
        if curr.heartrate is not None:
            hr_weighted += curr.heartrate * dt
            hr_time += dt
    if total_s <= 0 or total_dist <= 0 or hr_time <= 0:
        return None
    avg_hr = hr_weighted / hr_time
    return efficiency_factor(total_dist, total_s, avg_hr)


def compute_decoupling_pct(samples: list[StreamSample]) -> float | None:
    """Pa:HR aerobic decoupling: (EF_first_half - EF_second_half) / EF_first_half * 100."""
    if len(samples) < 4:
        return None
    mid = len(samples) // 2
    ef1 = _segment_ef(samples[: mid + 1])
    ef2 = _segment_ef(samples[mid:])
    if ef1 is None or ef2 is None or ef1 <= 0:
        return None
    return round((ef1 - ef2) / ef1 * 100.0, 2)


def zone1_fade_pct(samples: list[StreamSample], window_s: float = 600.0) -> float | None:
    """Pace fade between opening window and closing window (positive = slowed down)."""
    if len(samples) < 4:
        return None
    t0, t_end = samples[0].time_s, samples[-1].time_s
    if t_end - t0 < window_s * 2:
        return None
    start_seg = [s for s in samples if s.time_s <= t0 + window_s]
    end_seg = [s for s in samples if s.time_s >= t_end - window_s]
    v_start = [s.velocity_ms for s in start_seg if s.moving and s.velocity_ms and s.velocity_ms > 0]
    v_end = [s.velocity_ms for s in end_seg if s.moving and s.velocity_ms and s.velocity_ms > 0]
    if not v_start or not v_end:
        return None
    avg_start = statistics.fmean(v_start)
    avg_end = statistics.fmean(v_end)
    if avg_start <= 0:
        return None
    return round((avg_start - avg_end) / avg_start * 100.0, 2)


def cadence_spm(strava_cadence_per_leg: float) -> float:
    """Strava reports running cadence per leg; double it for total steps per minute."""
    return round(strava_cadence_per_leg * 2.0, 1)


def pace_variability_cv(split_paces_s_per_km: list[float]) -> float | None:
    valid = [p for p in split_paces_s_per_km if p > 0]
    if len(valid) < 2:
        return None
    mean = statistics.fmean(valid)
    if mean <= 0:
        return None
    return round(statistics.pstdev(valid) / mean, 4)


def grade_adjusted_pace_s_per_km(samples: list[StreamSample]) -> float | None:
    """Minetti-inspired grade-adjusted pace over moving samples."""
    weighted_gap = 0.0
    total_s = 0.0
    for i in range(1, len(samples)):
        prev, curr = samples[i - 1], samples[i]
        dt = curr.time_s - prev.time_s
        if dt <= 0 or not curr.moving or not curr.velocity_ms or curr.velocity_ms <= 0.3:
            continue
        grade = (curr.grade_pct or 0.0) / 100.0
        cost = (
            155.4 * grade**5
            - 30.4 * grade**4
            - 43.3 * grade**3
            + 46.3 * grade**2
            + 19.5 * grade
            + 3.6
        )
        factor = max(0.5, min(2.5, cost / 3.6))
        adj_velocity = curr.velocity_ms * factor
        if adj_velocity <= 0:
            continue
        weighted_gap += (1000.0 / adj_velocity) * dt
        total_s += dt
    if total_s <= 0:
        return None
    return round(weighted_gap / total_s, 1)


def compute_trimp(
    duration_min: float,
    avg_hr: float | None,
    resting_hr: int | None,
    max_hr: int | None,
) -> float | None:
    """Banister TRIMP using heart-rate reserve fraction."""
    if duration_min <= 0 or avg_hr is None or resting_hr is None or max_hr is None:
        return None
    if max_hr <= resting_hr:
        return None
    hrr = max(0.0, min(1.0, (avg_hr - resting_hr) / (max_hr - resting_hr)))
    return round(duration_min * hrr * 0.64 * math.exp(1.92 * hrr), 1)


def compute_acwr(acute_7d_load: float, chronic_28d_load: float) -> float | None:
    if chronic_28d_load <= 0:
        return None
    weekly_chronic = chronic_28d_load / 4.0
    if weekly_chronic <= 0:
        return None
    return round(acute_7d_load / weekly_chronic, 2)


def acwr_flag(acwr: float | None) -> str | None:
    if acwr is None:
        return None
    if acwr > 1.5:
        return "High spike — elevated injury risk (>1.5)"
    if acwr > 1.3:
        return "Caution — ramping aggressively (1.3–1.5)"
    if acwr < 0.8:
        return "Under-loading / tapering (<0.8)"
    return "Sweet spot (0.8–1.3)"


def splits_from_stream(samples: list[StreamSample], split_distance_m: float = 1000.0) -> list[SplitRecord]:
    if len(samples) < 2 or split_distance_m <= 0:
        return []
    splits: list[SplitRecord] = []
    start_time = samples[0].time_s
    start_dist = samples[0].distance_m or 0.0
    hr_weighted = 0.0
    hr_time = 0.0
    idx = 1

    for i in range(1, len(samples)):
        prev, curr = samples[i - 1], samples[i]
        dt = curr.time_s - prev.time_s
        if curr.moving and curr.heartrate is not None and dt > 0:
            hr_weighted += curr.heartrate * dt
            hr_time += dt

        dist = curr.distance_m
        if dist is None:
            continue
        covered = dist - start_dist
        if covered >= split_distance_m:
            elapsed = curr.time_s - start_time
            if elapsed > 0:
                splits.append(
                    SplitRecord(
                        split_index=idx,
                        distance_m=round(covered, 1),
                        time_s=round(elapsed, 1),
                        pace_s_per_km=round(elapsed / (covered / 1000.0), 1),
                        avg_hr=round(hr_weighted / hr_time, 1) if hr_time > 0 else None,
                    )
                )
                idx += 1
            start_time = curr.time_s
            start_dist = dist
            hr_weighted = 0.0
            hr_time = 0.0

    return splits


def _detect_intervals(laps: list[LapRecord], min_bouts: int = 3) -> list[str] | None:
    speeds = [lap.average_speed_ms for lap in laps if lap.average_speed_ms and lap.average_speed_ms > 0]
    if len(speeds) < min_bouts * 2 - 1:
        return None
    midpoint = statistics.fmean(speeds)
    fast = [s for s in speeds if s >= midpoint * 1.12]
    slow = [s for s in speeds if s <= midpoint * 0.88]
    if len(fast) >= min_bouts and len(slow) >= min_bouts - 1:
        return [f"Detected {len(fast)} fast laps alternating with {len(slow)} recovery laps."]
    return None


def _split_into_thirds(values: list[float]) -> list[list[float]]:
    n = len(values) // 3
    if n == 0:
        return []
    return [values[:n], values[n : 2 * n], values[2 * n :]]


def _is_progression(paces: list[float], tolerance: float = 0.02) -> bool:
    thirds = _split_into_thirds(paces)
    if not thirds:
        return False
    avgs = [statistics.fmean(t) for t in thirds]
    return avgs[0] > avgs[1] * (1.0 - tolerance) and avgs[1] > avgs[2] * (1.0 - tolerance) and avgs[0] > avgs[2] * 1.04


def classify_run(
    *,
    moving_time_s: float,
    distance_m: float,
    zone_pcts: dict[str, float],
    longest_z4plus_block_s: float,
    longest_z3_block_s: float,
    laps: list[LapRecord],
    split_paces_s_per_km: list[float],
    median_28d_distance_m: float | None,
    workout_type: int | None,
    is_best_effort_pr: bool,
) -> tuple[RunClassification, float, list[str]]:
    z1 = zone_pcts.get("Z1 Recovery", 0.0)
    z2 = zone_pcts.get("Z2 Aerobic", 0.0)
    z3 = zone_pcts.get("Z3 Tempo", 0.0)
    z4 = zone_pcts.get("Z4 Threshold", 0.0)
    z5 = zone_pcts.get("Z5 VO2max", 0.0)

    if workout_type == 1 or (is_best_effort_pr and (z4 + z5) >= 50.0):
        return RunClassification.RACE, 0.90, ["Strava workout_type=race or PR effort at high intensity."]

    interval_evidence = _detect_intervals(laps)
    if interval_evidence:
        return RunClassification.INTERVALS, 0.85, interval_evidence

    if longest_z4plus_block_s >= 900.0 or (z4 + z5) >= 40.0:
        return (
            RunClassification.THRESHOLD,
            0.80,
            [f"Longest Z4+ block: {longest_z4plus_block_s / 60:.1f} min; Z4+Z5 share: {z4 + z5:.0f}%."],
        )

    if longest_z3_block_s >= 900.0 or z3 >= 40.0:
        return (
            RunClassification.TEMPO,
            0.78,
            [f"Longest Z3 block: {longest_z3_block_s / 60:.1f} min; Z3 share: {z3:.0f}%."],
        )

    if len(split_paces_s_per_km) >= 3 and _is_progression(split_paces_s_per_km):
        return RunClassification.PROGRESSION, 0.72, ["Split paces got progressively faster across thirds."]

    if median_28d_distance_m and distance_m >= median_28d_distance_m * 1.4:
        return (
            RunClassification.LONG_RUN,
            0.82,
            [f"Distance {distance_m / 1000:.1f}km is ≥1.4x 28d median ({median_28d_distance_m / 1000:.1f}km)."],
        )
    if not median_28d_distance_m and moving_time_s >= 4500.0:
        return RunClassification.LONG_RUN, 0.65, [f"Duration {moving_time_s / 60:.0f} min exceeds 75 min."]

    if (z1 + z2) >= 75.0:
        return RunClassification.EASY_RECOVERY, 0.80, [f"Z1+Z2 accounted for {z1 + z2:.0f}% of moving time."]

    return RunClassification.UNCLASSIFIED, 0.40, ["Mixed intensity profile with no dominant pattern."]


def build_load_context(
    acute_7d_load: float,
    chronic_28d_load: float,
    *,
    weekly_distance_km: float,
    zone1_2_pct_28d: float,
) -> LoadContext:
    acwr = compute_acwr(acute_7d_load, chronic_28d_load) or 0.0
    z12 = round(max(0.0, min(100.0, zone1_2_pct_28d)), 1)
    return LoadContext(
        acute_7d_load=round(acute_7d_load, 1),
        chronic_28d_load=round(chronic_28d_load, 1),
        acwr=acwr,
        weekly_distance_km=round(weekly_distance_km, 2),
        zone1_2_pct_28d=z12,
        zone3_plus_pct_28d=round(100.0 - z12, 1),
    )
