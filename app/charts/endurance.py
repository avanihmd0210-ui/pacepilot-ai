"""Ten endurance chart presets (e01–e10)."""

from __future__ import annotations

from io import BytesIO

import numpy as np

from app.charts.theme import PALETTE, TEXT_COLOR, ZONE_COLORS, finalize, new_figure, style_legend
from app.metrics.endurance import ZoneBoundary
from app.models.streams import StreamSample
from app.models.workout import SplitRecord, ZoneTime


def e01_hr_zone_distribution(zone_times: list[ZoneTime]) -> BytesIO:
    fig, ax = new_figure()
    labels = [z.zone for z in zone_times]
    minutes = [z.seconds / 60.0 for z in zone_times]
    colors = [ZONE_COLORS.get(z.zone, PALETTE[0]) for z in zone_times]
    bars = ax.bar(labels, minutes, color=colors)
    for bar, z in zip(bars, zone_times, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{z.pct_of_moving_time:.0f}%",
            ha="center",
            va="bottom",
            color=TEXT_COLOR,
            fontsize=8.5,
        )
    ax.tick_params(axis="x", rotation=15)
    return finalize(fig, "Time in Heart-Rate Zone", ylabel="Minutes")


def e02_hr_over_time_zoned(samples: list[StreamSample], boundaries: list[ZoneBoundary]) -> BytesIO:
    fig, ax = new_figure()
    times_min = [s.time_s / 60.0 for s in samples if s.heartrate is not None]
    hrs = [s.heartrate for s in samples if s.heartrate is not None]
    for b in boundaries:
        ax.axhspan(b.low, b.high, color=ZONE_COLORS.get(b.name, PALETTE[0]), alpha=0.12)
    if times_min:
        ax.plot(times_min, hrs, color=TEXT_COLOR, linewidth=1.6)
    return finalize(fig, "Heart Rate Over Time (Zoned)", xlabel="Time (min)", ylabel="HR (bpm)")


def e03_pace_hr_dual(samples: list[StreamSample]) -> BytesIO:
    fig, ax1 = new_figure()
    times_min = [s.time_s / 60.0 for s in samples]
    paces = [1000.0 / s.velocity_ms / 60.0 if s.velocity_ms and s.velocity_ms > 0.3 else np.nan for s in samples]
    hrs = [s.heartrate if s.heartrate is not None else np.nan for s in samples]

    ax1.plot(times_min, paces, color=PALETTE[0], linewidth=1.5, label="Pace (min/km)")
    ax1.invert_yaxis()
    ax1.set_ylabel("Pace (min/km)", color=PALETTE[0])

    ax2 = ax1.twinx()
    ax2.plot(times_min, hrs, color=PALETTE[3], linewidth=1.4, alpha=0.85, label="HR (bpm)")
    ax2.set_ylabel("HR (bpm)", color=PALETTE[3])
    ax2.tick_params(colors=PALETTE[3], labelsize=9)
    return finalize(fig, "Pace vs Heart Rate", xlabel="Time (min)")


def e04_splits_bar(splits: list[SplitRecord]) -> BytesIO:
    fig, ax = new_figure()
    labels = [f"km {s.split_index}" for s in splits]
    paces_min = [s.pace_s_per_km / 60.0 for s in splits]
    ax.bar(labels, paces_min, color=PALETTE[1])
    for idx, p in enumerate(paces_min):
        mins = int(p)
        secs = int(round((p - mins) * 60))
        ax.text(idx, p, f"{mins}:{secs:02d}", ha="center", va="bottom", color=TEXT_COLOR, fontsize=8)
    ax.tick_params(axis="x", rotation=20)
    return finalize(fig, "Kilometer Splits", ylabel="Pace (min/km)")


def e05_decoupling(first_half_ef: float, second_half_ef: float) -> BytesIO:
    fig, ax = new_figure()
    ax.bar(["First Half", "Second Half"], [first_half_ef, second_half_ef], color=[PALETTE[1], PALETTE[5]])
    return finalize(fig, "Aerobic Decoupling (EF Comparison)", ylabel="Efficiency Factor (m/min/bpm)")


def e06_run_overlay(
    series_a: list[tuple[float, float]],
    series_b: list[tuple[float, float]],
    label_a: str,
    label_b: str,
    ylabel: str,
) -> BytesIO:
    fig, ax = new_figure()
    if series_a:
        ax.plot([x for x, _ in series_a], [y for _, y in series_a], color=PALETTE[0], linewidth=2, label=label_a)
    if series_b:
        ax.plot([x for x, _ in series_b], [y for _, y in series_b], color=PALETTE[2], linewidth=2, linestyle="--", label=label_b)
    style_legend(ax)
    return finalize(fig, "Run Overlay Comparison", xlabel="Distance (km)", ylabel=ylabel)


def e07_weekly_volume_zones(weekly: dict[str, dict[str, float]]) -> BytesIO:
    fig, ax = new_figure()
    weeks = list(weekly.keys())
    zones = list(ZONE_COLORS.keys())
    bottom = np.zeros(len(weeks))
    for zone in zones:
        vals = np.array([weekly[w].get(zone, 0.0) for w in weeks])
        ax.bar(weeks, vals, bottom=bottom, label=zone, color=ZONE_COLORS[zone])
        bottom += vals
    style_legend(ax)
    return finalize(fig, "Weekly Volume by HR Zone", ylabel="Minutes")


def e08_zone_mix_28d(zone1_2_pct: float, zone3_plus_pct: float) -> BytesIO:
    fig, ax = new_figure()
    ax.pie(
        [max(0.0, zone1_2_pct), max(0.0, zone3_plus_pct)],
        labels=["Easy (Z1–Z2)", "Hard (Z3+)"],
        colors=[PALETTE[1], PALETTE[3]],
        autopct="%1.0f%%",
        textprops={"color": TEXT_COLOR},
    )
    ax.grid(False)
    return finalize(fig, "28-Day Intensity Mix (80/20 Target)")


def e09_cadence_over_time(
    samples: list[tuple[float, float]],
    target_lo: float = 170.0,
    target_hi: float = 185.0,
) -> BytesIO:
    fig, ax = new_figure()
    ax.axhspan(target_lo, target_hi, color=PALETTE[1], alpha=0.14, label=f"Target ({target_lo:.0f}–{target_hi:.0f} spm)")
    if samples:
        ax.plot([t for t, _ in samples], [c for _, c in samples], color=PALETTE[0], linewidth=1.6)
    style_legend(ax)
    return finalize(fig, "Cadence Over Time", xlabel="Time (min)", ylabel="Steps/min")


def e10_elevation_hr(samples: list[StreamSample]) -> BytesIO:
    fig, ax1 = new_figure()
    times_min = [s.time_s / 60.0 for s in samples]
    alts = [s.altitude_m if s.altitude_m is not None else np.nan for s in samples]
    hrs = [s.heartrate if s.heartrate is not None else np.nan for s in samples]

    ax1.fill_between(times_min, alts, color=PALETTE[4], alpha=0.35, label="Elevation (m)")
    ax1.set_ylabel("Elevation (m)", color=PALETTE[4])

    ax2 = ax1.twinx()
    ax2.plot(times_min, hrs, color=PALETTE[3], linewidth=1.4, label="HR (bpm)")
    ax2.set_ylabel("HR (bpm)", color=PALETTE[3])
    ax2.tick_params(colors=PALETTE[3], labelsize=9)
    return finalize(fig, "Elevation vs Heart Rate", xlabel="Time (min)")
