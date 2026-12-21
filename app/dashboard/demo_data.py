"""Deterministic 365-day demo dataset for showcasing VayuFit without Strava."""

from __future__ import annotations

import math
import random
from datetime import UTC, date, datetime, timedelta
from functools import lru_cache


def _route_loop(seed: int, center_lat: float, center_lon: float, distance_km: float) -> list[list[float]]:
    """Generate a smooth, realistic closed GPS loop around a scenic park center."""
    rng = random.Random(seed)
    points = max(18, min(60, int(distance_km * 4)))
    radius_lat = (distance_km / 6.28) / 111.0
    radius_lon = radius_lat / max(0.3, math.cos(math.radians(center_lat)))
    phase = rng.uniform(0, math.tau)
    coords: list[list[float]] = []
    for i in range(points):
        t = (i / points) * math.tau
        wobble = 1.0 + 0.14 * math.sin(3 * t + phase) + 0.08 * math.cos(2 * t)
        lat = center_lat + radius_lat * wobble * math.sin(t)
        lon = center_lon + radius_lon * wobble * math.cos(t)
        coords.append([round(lat, 5), round(lon, 5)])
    coords.append(coords[0])
    return coords


def _build_splits_and_stream(distance_m: float, duration_s: int, avg_hr: int, elev_gain: float, seed: int) -> tuple[list[dict], dict]:
    rng = random.Random(seed)
    km_total = max(1, int(math.ceil(distance_m / 1000.0)))
    base_pace = duration_s / max(0.1, distance_m / 1000.0)
    splits: list[dict] = []
    for i in range(km_total):
        split_dist = 1000.0 if i < km_total - 1 else max(100.0, distance_m - 1000.0 * (km_total - 1))
        drift = (i / max(1, km_total - 1)) * 0.04
        pace = base_pace * (1.0 + drift + rng.uniform(-0.025, 0.025))
        hr = int(round(avg_hr - 6 + 14 * (i / max(1, km_total - 1)) + rng.uniform(-3, 3)))
        splits.append(
            {
                "split_index": i + 1,
                "distance_m": round(split_dist, 0),
                "time_s": round(pace * (split_dist / 1000.0), 1),
                "pace_s_per_km": round(pace, 1),
                "avg_hr": hr,
            }
        )

    steps = 40
    distances = [round((distance_m / 1000.0) * i / (steps - 1), 2) for i in range(steps)]
    elevation = [
        round(12.0 + elev_gain * 0.35 * (0.5 + 0.5 * math.sin(i * 0.25 + seed)) + rng.uniform(-1.5, 1.5), 1)
        for i in range(steps)
    ]
    paces = [round(base_pace * (0.97 + 0.07 * (i / (steps - 1)) + rng.uniform(-0.02, 0.02)), 1) for i in range(steps)]
    hrs = [int(round(avg_hr - 10 + 20 * (i / (steps - 1)) + rng.uniform(-3, 3))) for i in range(steps)]
    stream = {
        "distance_km": distances,
        "elevation_m": elevation,
        "pace_s_per_km": paces,
        "heartrate": hrs,
    }
    return splits, stream


@lru_cache(maxsize=1)
def build_demo_dataset() -> dict:
    """Return 365 days of deterministic hybrid-athlete activities & goals."""
    rng = random.Random(20260726)
    today = date.today()
    start_day = today - timedelta(days=364)

    run_titles = [
        "Morning Easy Aerobic Run",
        "Tempo Cruise — Riverfront",
        "Track Threshold 4×1000m",
        "Zone 2 Recovery Jog",
        "Sunday Progression Long Run",
        "Midweek Steady State",
    ]
    lift_titles = [
        "Upper Body Push/Pull",
        "Lower Body Strength",
        "Full Body Hypertrophy",
        "Push Power & Shoulders",
        "Pull & Posterior Chain",
    ]
    ride_titles = ["Endurance Zone 2 Ride", "Tempo Hill Ride", "Recovery Spin"]
    exercise_templates = {
        "Upper Body Push/Pull": [
            ("Bench Press (Barbell)", 80.0, 8),
            ("Incline Dumbbell Press", 30.0, 10),
            ("Lat Pulldown (Cable)", 65.0, 10),
            ("Seated Cable Row", 60.0, 10),
        ],
        "Lower Body Strength": [
            ("Back Squat (Barbell)", 105.0, 5),
            ("Romanian Deadlift (Barbell)", 90.0, 8),
            ("Walking Lunge (Dumbbell)", 20.0, 12),
            ("Calf Raise (Machine)", 70.0, 15),
        ],
        "Full Body Hypertrophy": [
            ("Shoulder Press (Dumbbell)", 25.0, 10),
            ("Pull Up (Bodyweight)", 0.0, 8),
            ("Goblet Squat (Dumbbell)", 32.0, 12),
            ("Face Pull (Cable)", 25.0, 15),
        ],
        "Push Power & Shoulders": [
            ("Bench Press (Barbell)", 85.0, 5),
            ("Overhead Press (Barbell)", 50.0, 6),
            ("Lateral Raise (Dumbbell)", 12.0, 15),
            ("Tricep Pushdown (Cable)", 32.5, 12),
        ],
        "Pull & Posterior Chain": [
            ("Deadlift (Barbell)", 130.0, 5),
            ("Barbell Row", 72.5, 8),
            ("Hammer Curl (Dumbbell)", 16.0, 10),
            ("Shrug (Dumbbell)", 35.0, 12),
        ],
    }

    activities: list[dict] = []
    strength_prs: list[dict] = []
    act_id = 900001
    day = start_day
    while day <= today:
        days_from_start = (day - start_day).days
        progress_factor = days_from_start / 364.0  # Athlete gets fitter over the year
        weekday = day.weekday()

        # Realistic weekly cadence: Tue/Thu/Sun run, Mon/Wed/Fri lift, occasional Sat ride
        chosen: str | None = None
        if weekday in {1, 3} and rng.random() < 0.88:
            chosen = "Run"
        elif weekday == 6 and rng.random() < 0.85:
            chosen = "LongRun"
        elif weekday in {0, 2, 4} and rng.random() < 0.82:
            chosen = "WeightTraining"
        elif weekday == 5 and rng.random() < 0.45:
            chosen = "Ride"

        if chosen is None:
            day += timedelta(days=1)
            continue

        start_dt = datetime(day.year, day.month, day.day, 6 if chosen != "WeightTraining" else 18, rng.choice([0, 15, 30]), tzinfo=UTC)

        if chosen in {"Run", "LongRun"}:
            if chosen == "LongRun":
                dist_km = round(12.0 + 9.0 * progress_factor + rng.uniform(-1.2, 1.8), 2)
                pace_s = 342.0 - 24.0 * progress_factor + rng.uniform(-8, 10)
                avg_hr = int(146 + rng.uniform(-5, 6))
                elev = round(dist_km * rng.uniform(7.5, 16.0), 0)
                title = run_titles[4]
            else:
                roll = rng.random()
                if roll < 0.45:
                    dist_km = round(rng.uniform(5.2, 8.5), 2)
                    pace_s = 348.0 - 22.0 * progress_factor + rng.uniform(-8, 8)
                    avg_hr = int(140 + rng.uniform(-4, 5))
                    title = rng.choice([run_titles[0], run_titles[3]])
                elif roll < 0.78:
                    dist_km = round(rng.uniform(7.5, 11.0), 2)
                    pace_s = 312.0 - 22.0 * progress_factor + rng.uniform(-7, 7)
                    avg_hr = int(162 + rng.uniform(-4, 5))
                    title = rng.choice([run_titles[1], run_titles[5]])
                else:
                    dist_km = round(rng.uniform(6.0, 9.0), 2)
                    pace_s = 298.0 - 20.0 * progress_factor + rng.uniform(-8, 8)
                    avg_hr = int(170 + rng.uniform(-4, 5))
                    title = run_titles[2]
                elev = round(dist_km * rng.uniform(5.0, 13.0), 0)

            distance_m = round(dist_km * 1000.0, 1)
            duration_s = int(round(dist_km * pace_s))
            cadence_spm = round(172.0 + 6.0 * progress_factor + rng.uniform(-2, 2), 1)
            hrr = max(0.25, min(0.95, (avg_hr - 52.0) / (190.0 - 52.0)))
            trimp = round((duration_s / 60.0) * hrr * 0.64 * math.exp(1.92 * hrr), 1)
            route = _route_loop(act_id, 12.9716, 77.5946, dist_km)
            splits, stream = _build_splits_and_stream(distance_m, duration_s, avg_hr, elev, act_id)

            activities.append(
                {
                    "id": act_id,
                    "sport_type": "Run",
                    "title": title,
                    "start_date": start_dt.isoformat(),
                    "date": day.isoformat(),
                    "distance_m": distance_m,
                    "duration_s": duration_s,
                    "moving_time_s": duration_s,
                    "pace_s_per_km": round(pace_s, 1),
                    "avg_hr": avg_hr,
                    "max_hr": min(192, avg_hr + rng.randint(10, 18)),
                    "elevation_gain_m": elev,
                    "cadence_spm": cadence_spm,
                    "suffer_score": int(round(trimp * 0.9)),
                    "trimp": trimp,
                    "total_volume_kg": 0.0,
                    "has_gps": True,
                    "data_source": "demo_gps",
                    "route": route,
                    "splits": splits,
                    "stream": stream,
                    "sets": [],
                    "briefing": (
                        f"**{title}** — {dist_km:.2f} km in {duration_s // 60} min.\n"
                        f"- Average pace `{int(pace_s // 60)}:{int(pace_s % 60):02d}/km` at `{avg_hr} bpm`.\n"
                        f"- Elevation gain `{elev:.0f} m`, cadence `{cadence_spm:.0f} spm`, TRIMP `{trimp:.1f}`.\n"
                        "- Solid aerobic discipline. Keep recovery runs strictly conversational."
                    ),
                }
            )
        elif chosen == "Ride":
            dist_km = round(rng.uniform(22.0, 42.0), 2)
            distance_m = round(dist_km * 1000.0, 1)
            duration_s = int(round(dist_km * rng.uniform(128.0, 152.0)))
            avg_hr = int(134 + rng.uniform(-6, 10))
            elev = round(dist_km * rng.uniform(7.0, 14.0), 0)
            trimp = round((duration_s / 60.0) * 0.72, 1)
            route = _route_loop(act_id, 12.9716, 77.5946, dist_km * 0.6)
            splits, stream = _build_splits_and_stream(distance_m, duration_s, avg_hr, elev, act_id)
            title = rng.choice(ride_titles)

            activities.append(
                {
                    "id": act_id,
                    "sport_type": "Ride",
                    "title": title,
                    "start_date": start_dt.isoformat(),
                    "date": day.isoformat(),
                    "distance_m": distance_m,
                    "duration_s": duration_s,
                    "moving_time_s": duration_s,
                    "pace_s_per_km": round(duration_s / dist_km, 1),
                    "avg_hr": avg_hr,
                    "max_hr": avg_hr + 18,
                    "elevation_gain_m": elev,
                    "cadence_spm": None,
                    "suffer_score": int(round(trimp * 0.85)),
                    "trimp": trimp,
                    "total_volume_kg": 0.0,
                    "has_gps": True,
                    "data_source": "demo_gps",
                    "route": route,
                    "splits": splits,
                    "stream": stream,
                    "sets": [],
                    "briefing": (
                        f"**{title}** — {dist_km:.1f} km cross-training ride.\n"
                        "- Low-impact aerobic volume supports running durability without pounding."
                    ),
                }
            )
        else:
            title = rng.choice(lift_titles)
            base_exs = exercise_templates[title]
            sets: list[dict] = []
            total_vol = 0.0
            for ex_name, base_w, base_reps in base_exs:
                w = round((base_w * (1.0 + 0.14 * progress_factor)) / 2.5) * 2.5 if base_w > 0 else 0.0
                for s_idx in range(3):
                    reps = max(3, base_reps - (1 if s_idx == 2 and rng.random() < 0.4 else 0))
                    mult = 2.0 if "Dumbbell" in ex_name else 1.0
                    total_vol += w * reps * mult
                    sets.append(
                        {
                            "exercise_name": ex_name,
                            "set_index": s_idx + 1,
                            "set_type": "normal",
                            "weight_kg": w,
                            "reps": reps,
                        }
                    )
            duration_s = int(rng.uniform(2700, 3900))
            activities.append(
                {
                    "id": act_id,
                    "sport_type": "WeightTraining",
                    "title": title,
                    "start_date": start_dt.isoformat(),
                    "date": day.isoformat(),
                    "distance_m": 0.0,
                    "duration_s": duration_s,
                    "moving_time_s": duration_s,
                    "pace_s_per_km": None,
                    "avg_hr": int(118 + rng.uniform(-6, 10)),
                    "max_hr": 148,
                    "elevation_gain_m": 0.0,
                    "cadence_spm": None,
                    "suffer_score": None,
                    "trimp": round((duration_s / 60.0) * 0.9, 1),
                    "total_volume_kg": round(total_vol, 0),
                    "has_gps": False,
                    "data_source": "demo_strength",
                    "route": [],
                    "splits": [],
                    "stream": None,
                    "sets": sets,
                    "briefing": (
                        f"**{title}** — {total_vol:,.0f} kg total volume across {len(sets)} working sets.\n"
                        "- Steady progressive overload maintained on primary compound lifts."
                    ),
                }
            )

        act_id += 1
        day += timedelta(days=1)

    # Sort newest first for convenient explorer queries
    activities.sort(key=lambda a: a["start_date"], reverse=True)

    # Add top strength PR milestones from the latest peak sessions
    strength_prs = [
        {"label": "Bench Press (e1RM)", "value": "104.2 kg", "date": (today - timedelta(days=11)).isoformat(), "category": "strength"},
        {"label": "Back Squat (5RM)", "value": "117.5 kg", "date": (today - timedelta(days=18)).isoformat(), "category": "strength"},
        {"label": "Deadlift (5RM)", "value": "147.5 kg", "date": (today - timedelta(days=9)).isoformat(), "category": "strength"},
    ]

    return {
        "activities": activities,
        "strength_prs": strength_prs,
        "profile": {
            "max_hr": 190,
            "resting_hr": 52,
            "lthr": 170,
            "bodyweight_kg": 74.0,
            "weight_unit": "kg",
            "distance_unit": "km",
            "training_goal": "Hybrid — sub-1:45 Half Marathon + strength maintenance",
            "weekly_distance_goal_km": 40.0,
            "race_name": "Spring Half Marathon",
            "race_date": (today + timedelta(days=56)).isoformat(),
            "race_distance_km": 21.1,
            "race_target_time_s": 6300,
        },
    }
