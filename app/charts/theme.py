"""Shared VayuFit dark-mode matplotlib theme (Agg backend, in-memory PNG)."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.figure import Figure

BG_COLOR = "#0F141C"
PANEL_COLOR = "#161E29"
GRID_COLOR = "#253142"
TEXT_COLOR = "#E6EDF5"
MUTED_COLOR = "#8B9CB3"

PALETTE: tuple[str, ...] = (
    "#38BDF8",  # sky
    "#34D399",  # emerald
    "#FBBF24",  # amber
    "#F87171",  # coral
    "#A78BFA",  # violet
    "#FB923C",  # orange
)

ZONE_COLORS: dict[str, str] = {
    "Z1 Recovery": "#60A5FA",
    "Z2 Aerobic": "#34D399",
    "Z3 Tempo": "#FBBF24",
    "Z4 Threshold": "#FB923C",
    "Z5 VO2max": "#F87171",
}


def color_for_index(idx: int) -> str:
    return PALETTE[idx % len(PALETTE)]


def new_figure(*, rows: int = 1, cols: int = 1, width: float = 8.0, height: float = 4.6) -> tuple[Figure, Any]:
    fig, axes = plt.subplots(rows, cols, figsize=(width, height), dpi=140)
    fig.patch.set_facecolor(BG_COLOR)
    ax_list = axes.ravel() if hasattr(axes, "ravel") else [axes]
    for ax in ax_list:
        ax.set_facecolor(PANEL_COLOR)
        ax.tick_params(colors=MUTED_COLOR, labelsize=9)
        ax.xaxis.label.set_color(TEXT_COLOR)
        ax.yaxis.label.set_color(TEXT_COLOR)
        for spine in ax.spines.values():
            spine.set_color(GRID_COLOR)
        ax.grid(color=GRID_COLOR, linestyle="--", linewidth=0.6, alpha=0.7)
        ax.set_axisbelow(True)
    return fig, axes


def style_legend(ax, **kwargs) -> None:
    legend = ax.legend(facecolor=PANEL_COLOR, edgecolor=GRID_COLOR, labelcolor=TEXT_COLOR, fontsize=8.5, **kwargs)
    if legend:
        legend.get_frame().set_alpha(0.92)


def finalize(fig: Figure, title: str, *, xlabel: str = "", ylabel: str = "") -> BytesIO:
    fig.suptitle(title, color=TEXT_COLOR, fontsize=12.5, fontweight="bold", y=0.97)
    if fig.axes:
        ax = fig.axes[0]
        if xlabel:
            ax.set_xlabel(xlabel, color=TEXT_COLOR, fontsize=9.5)
        if ylabel:
            ax.set_ylabel(ylabel, color=TEXT_COLOR, fontsize=9.5)
    fig.text(0.985, 0.015, "VayuFit", ha="right", va="bottom", color=MUTED_COLOR, fontsize=7.5, alpha=0.75)
    fig.tight_layout(rect=(0.0, 0.03, 1.0, 0.93))
    buffer = BytesIO()
    fig.savefig(buffer, format="png", facecolor=BG_COLOR, dpi=140)
    plt.close(fig)
    buffer.seek(0)
    return buffer
