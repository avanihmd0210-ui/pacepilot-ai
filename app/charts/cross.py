"""Two cross-sport chart presets (x01–x02)."""

from __future__ import annotations

from datetime import date, timedelta
from io import BytesIO

import numpy as np

from app.charts.theme import PALETTE, finalize, new_figure, style_legend


def x01_training_load_acwr(
    acute_series: list[tuple[date, float]],
    chronic_series: list[tuple[date, float]],
) -> BytesIO:
    fig, ax = new_figure()
    if acute_series:
        ax.plot([d for d, _ in acute_series], [v for _, v in acute_series], color=PALETTE[3], linewidth=2.0, label="Acute (7d)")
    if chronic_series:
        ax.plot([d for d, _ in chronic_series], [v for _, v in chronic_series], color=PALETTE[0], linewidth=2.0, linestyle="--", label="Chronic (28d/4)")
    style_legend(ax)
    fig.autofmt_xdate()
    return finalize(fig, "Training Load: Acute vs Chronic (ACWR)", ylabel="Load")


def x02_consistency_calendar(activities: list[tuple[date, str]], weeks: int = 12) -> BytesIO:
    fig, ax = new_figure(width=8.5, height=3.2)
    today = max((d for d, _ in activities), default=date.today())
    start = today - timedelta(days=weeks * 7 - 1)
    score: dict[date, int] = {}
    for d, sport in activities:
        val = 2 if sport == "WeightTraining" else 3
        score[d] = max(score.get(d, 0), val)

    grid = np.zeros((7, weeks))
    for offset in range(weeks * 7):
        cur = start + timedelta(days=offset)
        grid[cur.weekday(), offset // 7] = score.get(cur, 0)

    ax.imshow(grid, cmap="PuBuGn", aspect="auto", vmin=0, vmax=3)
    ax.set_yticks(range(7))
    ax.set_yticklabels(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"])
    ax.set_xticks(range(weeks))
    ax.set_xticklabels([f"W{i + 1}" for i in range(weeks)])
    ax.grid(False)
    return finalize(fig, f"Cross-Training Consistency ({weeks} Weeks)")
