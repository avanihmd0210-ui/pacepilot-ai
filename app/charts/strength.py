"""Twelve strength-training chart presets (s01–s12)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from io import BytesIO

import numpy as np

from app.charts.theme import (
    GRID_COLOR,
    MUTED_COLOR,
    PALETTE,
    TEXT_COLOR,
    color_for_index,
    finalize,
    new_figure,
    style_legend,
)
from app.models.workout import MuscleGroupVolume, SetRecord


def s01_volume_by_muscle(muscle_volumes: list[MuscleGroupVolume]) -> BytesIO:
    fig, ax = new_figure()
    labels = [m.muscle_group.title() for m in muscle_volumes]
    values = [m.volume_kg for m in muscle_volumes]
    colors = [color_for_index(i) for i in range(len(labels))]
    ax.barh(labels[::-1], values[::-1], color=colors[::-1])
    for idx, val in enumerate(values[::-1]):
        ax.text(val, idx, f" {val:.0f} kg", va="center", color=TEXT_COLOR, fontsize=8.5)
    return finalize(fig, "Volume by Muscle Group", xlabel="Total Volume (kg)")


def s02_volume_trend(sessions: list[tuple[datetime, float]]) -> BytesIO:
    fig, ax = new_figure()
    dates = [d for d, _ in sessions]
    vols = [v for _, v in sessions]
    ax.plot(dates, vols, marker="o", linewidth=2.2, color=PALETTE[0])
    ax.fill_between(dates, vols, alpha=0.16, color=PALETTE[0])
    fig.autofmt_xdate()
    return finalize(fig, "Session Volume Trend", ylabel="Volume (kg)")


def s03_e1rm_trend(exercise_name: str, points: list[tuple[datetime, float]]) -> BytesIO:
    fig, ax = new_figure()
    dates = [d for d, _ in points]
    vals = [v for _, v in points]
    ax.plot(dates, vals, marker="o", linewidth=2.4, color=PALETTE[1])
    if vals:
        best_idx = int(np.argmax(vals))
        ax.scatter([dates[best_idx]], [vals[best_idx]], s=90, color=PALETTE[2], zorder=5, label=f"Best: {vals[best_idx]:.1f} kg")
        style_legend(ax)
    fig.autofmt_xdate()
    return finalize(fig, f"Estimated 1RM Trend — {exercise_name}", ylabel="e1RM (kg)")


def s04_set_breakdown(exercise_name: str, sets: list[SetRecord]) -> BytesIO:
    fig, ax = new_figure()
    labels = [f"S{s.set_index + 1}" for s in sets]
    loads = [s.weight_kg for s in sets]
    bars = ax.bar(labels, loads, color=PALETTE[0])
    for bar, s in zip(bars, sets, strict=True):
        ax.text(
            bar.get_x() + bar.get_width() / 2,
            bar.get_height(),
            f"{s.reps}r",
            ha="center",
            va="bottom",
            color=TEXT_COLOR,
            fontsize=8.5,
        )
    return finalize(fig, f"Set Breakdown — {exercise_name}", xlabel="Set", ylabel="Load (kg)")


def s05_session_vs_last(current: dict[str, float], previous: dict[str, float]) -> BytesIO:
    fig, ax = new_figure()
    keys = sorted(set(current) | set(previous))
    x = np.arange(len(keys))
    width = 0.36
    ax.bar(x - width / 2, [previous.get(k, 0.0) for k in keys], width, label="Previous", color=MUTED_COLOR)
    ax.bar(x + width / 2, [current.get(k, 0.0) for k in keys], width, label="Today", color=PALETTE[1])
    ax.set_xticks(x)
    ax.set_xticklabels([k.title() for k in keys], rotation=20, ha="right")
    style_legend(ax)
    return finalize(fig, "Session vs Last Time", ylabel="Volume (kg)")


def s06_weekly_sets_vs_target(
    weekly_sets: dict[str, float],
    target_lo: float = 10.0,
    target_hi: float = 20.0,
) -> BytesIO:
    fig, ax = new_figure()
    labels = list(weekly_sets.keys())
    vals = [weekly_sets[k] for k in labels]
    ax.axhspan(target_lo, target_hi, color=PALETTE[1], alpha=0.14, label=f"Target ({target_lo:.0f}–{target_hi:.0f})")
    ax.bar([lbl.title() for lbl in labels], vals, color=PALETTE[0])
    style_legend(ax)
    ax.tick_params(axis="x", rotation=20)
    return finalize(fig, "Weekly Sets vs Target Band", ylabel="Weighted Sets")


def s07_rep_range_mix(counts: dict[str, int]) -> BytesIO:
    fig, ax = new_figure()
    labels = list(counts.keys())
    vals = [counts[k] for k in labels]
    colors = [color_for_index(i) for i in range(len(labels))]
    if sum(vals) > 0:
        ax.pie(vals, labels=[lbl.title() for lbl in labels], colors=colors, autopct="%1.0f%%", textprops={"color": TEXT_COLOR})
    else:
        ax.text(0.5, 0.5, "No working sets", ha="center", va="center", color=MUTED_COLOR)
    ax.grid(False)
    return finalize(fig, "Rep-Range Distribution")


def s08_pr_timeline(prs: list[tuple[datetime, str, float]]) -> BytesIO:
    fig, ax = new_figure()
    if prs:
        dates = [p[0] for p in prs]
        vals = [p[2] for p in prs]
        ax.scatter(dates, vals, s=80, color=PALETTE[2])
        for dt, name, val in prs:
            ax.annotate(name[:12], (dt, val), xytext=(4, 4), textcoords="offset points", color=TEXT_COLOR, fontsize=7.5)
    fig.autofmt_xdate()
    return finalize(fig, "Personal Record Timeline", ylabel="Value (kg / reps)")


def s09_load_reps_scatter(sets: list[tuple[float, int]], exercise_name: str) -> BytesIO:
    fig, ax = new_figure()
    if sets:
        weights = [w for w, _ in sets]
        reps = [r for _, r in sets]
        ax.scatter(reps, weights, s=65, alpha=0.85, color=PALETTE[4])
    return finalize(fig, f"Load vs Reps — {exercise_name}", xlabel="Reps", ylabel="Weight (kg)")


def s10_muscle_balance_radar(balance: dict[str, float]) -> BytesIO:
    import matplotlib.pyplot as plt

    labels = [k.title() for k in balance]
    values = [balance[k] for k in balance]
    fig = plt.figure(figsize=(6.4, 5.4), dpi=140)
    fig.patch.set_facecolor("#0F141C")
    ax = fig.add_subplot(111, polar=True)
    ax.set_facecolor("#161E29")
    if labels:
        angles = np.linspace(0, 2 * np.pi, len(labels), endpoint=False).tolist()
        angles += angles[:1]
        values_closed = values + values[:1]
        ax.plot(angles, values_closed, color=PALETTE[0], linewidth=2)
        ax.fill(angles, values_closed, color=PALETTE[0], alpha=0.25)
        ax.set_xticks(angles[:-1])
        ax.set_xticklabels(labels, color=TEXT_COLOR, fontsize=8.5)
    ax.tick_params(colors=MUTED_COLOR, labelsize=7.5)
    ax.grid(color=GRID_COLOR, linewidth=0.7)
    return finalize(fig, "Muscle-Group Balance")


def s11_intensity_distribution(pct_of_e1rm: list[float]) -> BytesIO:
    fig, ax = new_figure()
    if pct_of_e1rm:
        ax.hist(pct_of_e1rm, bins=10, color=PALETTE[5], edgecolor="#0F141C", alpha=0.9)
    return finalize(fig, "Intensity Distribution (% e1RM)", xlabel="% of e1RM", ylabel="Sets")


def s12_frequency_heatmap(session_dates: list[date], weeks: int = 12) -> BytesIO:
    fig, ax = new_figure(width=8.5, height=3.2)
    today = max(session_dates) if session_dates else date.today()
    start = today - timedelta(days=weeks * 7 - 1)
    counts: dict[date, int] = {}
    for d in session_dates:
        counts[d] = counts.get(d, 0) + 1

    grid = np.zeros((7, weeks))
    for day_offset in range(weeks * 7):
        cur = start + timedelta(days=day_offset)
        col = day_offset // 7
        row = cur.weekday()
        grid[row, col] = counts.get(cur, 0)

    ax.imshow(grid, cmap="YlGn", aspect="auto", vmin=0, vmax=max(2.0, float(grid.max())))
    ax.set_yticks(range(7))
    ax.set_yticklabels(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
    ax.set_xticks(range(weeks))
    ax.set_xticklabels([f"W{i + 1}" for i in range(weeks)])
    ax.grid(False)
    return finalize(fig, f"Training Frequency ({weeks} Weeks)")
