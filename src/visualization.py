"""
visualization.py -- Charts for the Augusta 2026 Medium article.

Generates:
  1. Win probability bar chart (top 15 players)
  2. Placement probability heatmap (top 20 x win/top5/top10/top20)
  3. Augusta Course-Fit Score breakdown (stacked bar -- SG components)
  4. Value vs Odds scatter (model prob vs bookmaker implied prob)
  5. Historical Augusta performance table image
"""

import pandas as pd
import numpy as np
import matplotlib.pyplot as plt
import matplotlib.patches as mpatches
import seaborn as sns
from pathlib import Path

from src.config import CHARTS_DIR, AUGUSTA_SG_WEIGHTS

# ── Style ─────────────────────────────────────────────────────────────────────
MASTERS_GREEN  = "#1B5E20"
MASTERS_YELLOW = "#F9A825"
MASTERS_WHITE  = "#FAFAFA"
ACCENT_RED     = "#B71C1C"

plt.rcParams.update({
    "figure.facecolor": MASTERS_WHITE,
    "axes.facecolor":   MASTERS_WHITE,
    "font.family":      "sans-serif",
    "font.size":        11,
    "axes.spines.top":  False,
    "axes.spines.right": False,
})


def _save_fig(fig: plt.Figure, name: str, dpi: int = 150) -> Path:
    path = CHARTS_DIR / f"{name}.png"
    fig.savefig(path, dpi=dpi, bbox_inches="tight", facecolor=MASTERS_WHITE)
    plt.close(fig)
    print(f"  Chart saved -> {path}")
    return path


# ── Chart 1: Win Probability Bar Chart ───────────────────────────────────────

def plot_win_probabilities(results: pd.DataFrame, top_n: int = 15) -> Path:
    """Horizontal bar chart of win probabilities for top N players."""
    df = results.head(top_n).copy()
    df = df.sort_values("win_prob")  # ascending for horizontal bar

    fig, ax = plt.subplots(figsize=(10, 7))

    colors = [MASTERS_GREEN if i >= len(df) - 3 else "#4CAF50"
              for i in range(len(df))]

    bars = ax.barh(df["player_name"], df["win_prob"] * 100,
                   color=colors, edgecolor="white", linewidth=0.5)

    # Value labels
    for bar, val in zip(bars, df["win_prob"] * 100):
        ax.text(bar.get_width() + 0.1, bar.get_y() + bar.get_height() / 2,
                f"{val:.1f}%", va="center", fontsize=9, color="#333333")

    ax.set_xlabel("Win Probability (%)", fontsize=11)
    ax.set_title("Augusta 2026 Masters\nWin Probability -- Monte Carlo (50,000 Simulations)",
                 fontsize=13, fontweight="bold", color=MASTERS_GREEN, pad=15)
    ax.xaxis.set_major_formatter(plt.FuncFormatter(lambda x, _: f"{x:.0f}%"))

    # Watermark
    fig.text(0.99, 0.01, "Model: Augusta Course-Fit + Monte Carlo",
             ha="right", fontsize=7, color="gray", style="italic")

    fig.tight_layout()
    return _save_fig(fig, "01_win_probabilities")


# ── Chart 2: Placement Probability Heatmap ───────────────────────────────────

def plot_placement_heatmap(results: pd.DataFrame, top_n: int = 20) -> Path:
    """Heatmap of win/top-5/top-10/top-20 probabilities for top N players."""
    df = results.head(top_n).copy()

    prob_cols = ["win_prob", "top5_prob", "top10_prob", "top20_prob"]
    present   = [c for c in prob_cols if c in df.columns]
    matrix    = df[present].values * 100

    labels = [c.replace("_prob", "").replace("win", "Win")
               .replace("top", "Top-").replace("-", "").replace("Top", "Top-")
              for c in present]
    labels = ["Win", "Top 5", "Top 10", "Top 20"][:len(present)]

    fig, ax = plt.subplots(figsize=(9, 10))

    sns.heatmap(
        matrix,
        ax=ax,
        xticklabels=labels,
        yticklabels=df["player_name"].tolist(),
        cmap="Greens",
        annot=True,
        fmt=".1f",
        linewidths=0.4,
        linecolor="#cccccc",
        cbar_kws={"label": "Probability (%)"},
    )

    ax.set_title("Augusta 2026 -- Placement Probability Heatmap",
                 fontsize=13, fontweight="bold", color=MASTERS_GREEN, pad=15)
    ax.tick_params(axis="x", labelsize=10)
    ax.tick_params(axis="y", labelsize=9)

    fig.tight_layout()
    return _save_fig(fig, "02_placement_heatmap")


# ── Chart 3: Augusta Course-Fit Score Breakdown ───────────────────────────────

def plot_course_fit_breakdown(results: pd.DataFrame, top_n: int = 15) -> Path:
    """
    Stacked horizontal bar chart showing how each SG component contributes
    to a player's Augusta Course-Fit Score.
    """
    sg_map = {
        "sg_app":  ("Approach (SG:APP)",     "#1B5E20"),
        "sg_putt": ("Putting (SG:PUT)",       "#388E3C"),
        "sg_ott":  ("Off-the-Tee (SG:OTT)",  "#66BB6A"),
        "sg_atg":  ("Around-Green (SG:ATG)", "#A5D6A7"),
    }
    weights = AUGUSTA_SG_WEIGHTS

    df = results.head(top_n).copy()

    # Check which SG columns exist
    available = {k: v for k, v in sg_map.items() if k in df.columns}
    if not available:
        print("  Skipping course-fit breakdown: no SG columns in results.")
        return None

    df = df.sort_values("course_fit_score_adj", ascending=True)

    fig, ax = plt.subplots(figsize=(11, 7))

    left = np.zeros(len(df))
    for col, (label, color) in available.items():
        contribution = df[col].fillna(0) * weights.get(col, 0)
        ax.barh(df["player_name"], contribution, left=left,
                color=color, label=label, edgecolor="white", linewidth=0.4)
        left += contribution.values

    ax.axvline(0, color="gray", linewidth=0.8, linestyle="--", alpha=0.5)
    ax.set_xlabel("Weighted SG Contribution (strokes vs. field avg.)", fontsize=10)
    ax.set_title("Augusta Course-Fit Score -- SG Component Breakdown",
                 fontsize=13, fontweight="bold", color=MASTERS_GREEN, pad=15)
    ax.legend(loc="lower right", fontsize=9)

    fig.tight_layout()
    return _save_fig(fig, "03_course_fit_breakdown")


# ── Chart 4: Value vs Odds Scatter ───────────────────────────────────────────

def plot_value_scatter(results: pd.DataFrame) -> Path:
    """
    Scatter plot: model win probability vs bookmaker implied probability.
    Points above the diagonal = model sees value (underpriced).
    Points below = overpriced favorites.
    """
    df = results.dropna(subset=["implied_prob", "win_prob"]).copy()
    if df.empty:
        print("  Skipping value scatter: no odds data available.")
        return None

    fig, ax = plt.subplots(figsize=(9, 7))

    # Color by value direction
    colors = [MASTERS_GREEN if v > 0.005 else (ACCENT_RED if v < -0.005 else "gray")
              for v in df["value_edge"]]

    ax.scatter(df["implied_prob"] * 100, df["win_prob"] * 100,
               c=colors, s=100, alpha=0.85, edgecolors="white", linewidths=0.5)

    # Diagonal = fair value line
    max_val = max(df["implied_prob"].max(), df["win_prob"].max()) * 100 + 2
    ax.plot([0, max_val], [0, max_val], "k--", linewidth=0.8, alpha=0.4, label="Fair Value")

    # Annotate key players
    for _, row in df.iterrows():
        if abs(row["value_edge"]) > 0.01 or row["win_prob"] > 0.08:
            ax.annotate(row["player_name"].split()[-1],
                        (row["implied_prob"] * 100, row["win_prob"] * 100),
                        xytext=(5, 3), textcoords="offset points", fontsize=8, color="#333")

    # Shaded regions
    ax.fill_between([0, max_val], [0, max_val], max_val,
                    alpha=0.04, color=MASTERS_GREEN, label="Model Value (above)")
    ax.fill_between([0, max_val], 0, [0, max_val],
                    alpha=0.04, color=ACCENT_RED, label="Overpriced (below)")

    ax.set_xlabel("Bookmaker Implied Probability (%)", fontsize=11)
    ax.set_ylabel("Model Win Probability (%)", fontsize=11)
    ax.set_title("Augusta 2026 -- Model vs. Bookmaker\nWhere Does the Value Lie?",
                 fontsize=13, fontweight="bold", color=MASTERS_GREEN, pad=15)

    value_patch = mpatches.Patch(color=MASTERS_GREEN, alpha=0.6, label="Model Value")
    over_patch  = mpatches.Patch(color=ACCENT_RED,   alpha=0.6, label="Overpriced")
    ax.legend(handles=[value_patch, over_patch], fontsize=9)

    fig.tight_layout()
    return _save_fig(fig, "04_value_scatter")


# ── Chart 5: Augusta Track Record Table ──────────────────────────────────────

def plot_track_record_table(results: pd.DataFrame, top_n: int = 15) -> Path:
    """Visual table of Augusta historical performance for top N players."""
    df = results.head(top_n).copy()
    cols_map = {
        "player_name":        "Player",
        "best_finish":        "Best Finish",
        "augusta_appearances": "Appearances",
        "augusta_bonus":       "Course Bonus",
    }
    present = {k: v for k, v in cols_map.items() if k in df.columns}
    table_df = df[list(present.keys())].rename(columns=present)

    # Format
    if "Best Finish" in table_df.columns:
        table_df["Best Finish"] = table_df["Best Finish"].apply(
            lambda x: "Win" if x == 1 else ("--" if x == 999 else f"T{int(x)}")
        )
    if "Course Bonus" in table_df.columns:
        table_df["Course Bonus"] = table_df["Course Bonus"].apply(lambda x: f"×{x:.2f}")

    fig, ax = plt.subplots(figsize=(9, 5))
    ax.axis("off")

    tbl = ax.table(
        cellText=table_df.values,
        colLabels=table_df.columns,
        cellLoc="center",
        loc="center",
    )
    tbl.auto_set_font_size(False)
    tbl.set_fontsize(9)
    tbl.scale(1.2, 1.8)

    # Header style
    for j in range(len(table_df.columns)):
        tbl[(0, j)].set_facecolor(MASTERS_GREEN)
        tbl[(0, j)].set_text_props(color="white", fontweight="bold")

    # Alternating rows
    for i in range(1, len(table_df) + 1):
        color = "#E8F5E9" if i % 2 == 0 else MASTERS_WHITE
        for j in range(len(table_df.columns)):
            tbl[(i, j)].set_facecolor(color)

    ax.set_title("Augusta Track Record -- Top Contenders",
                 fontsize=13, fontweight="bold", color=MASTERS_GREEN, pad=20)

    fig.tight_layout()
    return _save_fig(fig, "05_track_record_table")


# ── Full Chart Pipeline ───────────────────────────────────────────────────────

def generate_all_charts(results: pd.DataFrame) -> list[Path]:
    """Generate all charts for the article. Returns list of saved paths."""
    print("\n[Visualization] Generating article charts...")
    paths = []
    paths.append(plot_win_probabilities(results))
    paths.append(plot_placement_heatmap(results))
    paths.append(plot_course_fit_breakdown(results))
    if "implied_prob" in results.columns:
        paths.append(plot_value_scatter(results))
    paths.append(plot_track_record_table(results))
    print(f"  {len([p for p in paths if p])} charts generated.\n")
    return [p for p in paths if p]


if __name__ == "__main__":
    # Quick test with dummy data
    from src.simulation import run_simulation, add_implied_odds
    dummy = pd.DataFrame({
        "player_name":          ["Scheffler", "McIlroy", "Schauffele", "Morikawa",
                                 "Hovland", "Rahm", "Fleetwood", "DeChambeau"],
        "course_fit_score":     [2.1, 1.8, 1.5, 1.4, 1.2, 1.3, 1.1, 1.0],
        "course_fit_score_adj": [2.27, 1.87, 1.57, 1.46, 1.21, 1.35, 1.12, 1.01],
        "augusta_bonus":        [1.08, 1.04, 1.04, 1.04, 1.02, 1.04, 1.02, 1.00],
        "best_finish":          [1, 2, 3, 5, 8, 1, 20, 10],
        "augusta_appearances":  [3, 10, 3, 4, 3, 5, 4, 4],
        "sg_ott":               [0.8,  0.5, 0.6, 0.5, 0.9, 0.3, 0.4, 1.2],
        "sg_app":               [1.2,  0.9, 0.7, 1.0, 0.7, 1.1, 0.8, 0.5],
        "sg_atg":               [0.3,  0.2, 0.4, 0.2, 0.1, 0.3, 0.2, 0.2],
        "sg_putt":              [0.1,  0.6, 0.3, 0.4, 0.1, 0.5, 0.2, 0.1],
        "sg_total":             [2.4,  2.2, 2.0, 2.1, 1.8, 2.2, 1.6, 2.0],
    })
    sim = run_simulation(dummy, n_sims=5_000)
    sim = add_implied_odds(sim)
    generate_all_charts(sim)
