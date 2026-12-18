"""Time-series stream samples and lap records returned by Strava's endurance APIs."""

from __future__ import annotations

from pydantic import BaseModel


class StreamSample(BaseModel):
    time_s: float
    heartrate: float | None = None
    distance_m: float | None = None
    velocity_ms: float | None = None
    grade_pct: float | None = None
    cadence: float | None = None  # single-leg rpm as reported by Strava
    altitude_m: float | None = None
    moving: bool = True


class LapRecord(BaseModel):
    lap_index: int
    distance_m: float
    moving_time_s: float
    average_heartrate: float | None = None
    average_speed_ms: float | None = None
