"""
article_generator.py -- Generates a Medium-ready article draft in Markdown.

The article follows the structure of data-driven golf prediction articles:
  1. Hook / intro
  2. Methodology (brief, accessible)
  3. Augusta course breakdown
  4. Model results -- full table
  5. Top picks (narrative, per player)
  6. Odds value analysis
  7. Sleeper picks
  8. Conclusion
"""

import pandas as pd
from datetime import datetime
from pathlib import Path

from src.config import OUTPUT_DIR, N_SIMULATIONS


# ── Helpers ───────────────────────────────────────────────────────────────────

def _prob(val, decimals=1) -> str:
    if pd.isna(val):
        return "N/A"
    return f"{val * 100:.{decimals}f}%"


def _odds(val) -> str:
    if pd.isna(val):
        return "N/A"
    return f"+{int(val)}" if val > 0 else str(int(val))


def _finish(val) -> str:
    if pd.isna(val) or val == 999:
        return "No history"
    return "Champion" if val == 1 else f"T{int(val)}"


# ── Narrative Generator ───────────────────────────────────────────────────────

def _player_narrative(row: pd.Series, rank: int) -> str:
    """Generate a paragraph about a top pick."""
    name = row["player_name"]
    win  = _prob(row.get("win_prob"))
    t5   = _prob(row.get("top5_prob"))
    t10  = _prob(row.get("top10_prob"))
    t20  = _prob(row.get("top20_prob"))
    score = row.get("course_fit_score_adj", 0)
    bonus = row.get("augusta_bonus", 1.0)
    best  = _finish(row.get("best_finish"))
    app   = int(row.get("augusta_appearances", 0))
    sg_app  = row.get("sg_app", None)
    sg_putt = row.get("sg_putt", None)
    sg_ott  = row.get("sg_ott", None)
    odds_str = row.get("odds_display", "N/A")
    edge = row.get("value_edge", None)

    # SG highlights
    strengths = []
    if sg_app  is not None and sg_app  > 0.7: strengths.append(f"elite iron play (SG:APP {sg_app:+.2f})")
    if sg_putt is not None and sg_putt > 0.4: strengths.append(f"outstanding putting (SG:PUT {sg_putt:+.2f})")
    if sg_ott  is not None and sg_ott  > 0.5: strengths.append(f"significant off-the-tee advantage (SG:OTT {sg_ott:+.2f})")

    strength_text = (
        f"His model strengths include {', '.join(strengths)}." if strengths
        else "His balanced skill profile translates well to Augusta's demands."
    )

    # Value commentary
    if edge is not None and not pd.isna(edge):
        if edge > 0.015:
            value_text = f"At {odds_str}, the model sees **{edge*100:.1f}% edge** over implied odds -- strong value."
        elif edge < -0.01:
            value_text = f"Current odds ({odds_str}) price him slightly above model value -- proceed with caution."
        else:
            value_text = f"Odds ({odds_str}) are roughly in line with model expectations."
    else:
        value_text = ""

    # Augusta experience
    exp_text = (
        f"A past champion ({best}), Augusta suits his game perfectly."
        if bonus >= 1.07 else
        f"With {app} previous Masters appearances (best: {best}), he knows this track."
        if app > 3 else
        f"Relatively new to Augusta ({app} appearances), but the numbers suggest he fits the course."
    )

    para = f"""### #{rank}. {name} -- Win: {win} | Top-5: {t5} | Top-10: {t10} | Top-20: {t20}

{exp_text} {strength_text}

The model's **Augusta Course-Fit Score: {score:.3f}** (adjusted for track record bonus ×{bonus:.2f}).
{value_text}

---"""
    return para


# ── Main Article Builder ──────────────────────────────────────────────────────

def generate_article(results: pd.DataFrame,
                     top_picks: int = 5,
                     sleeper_rank_start: int = 8,
                     sleeper_rank_end: int = 15) -> str:
    """
    Build full Medium article as a Markdown string.

    Parameters
    ----------
    results         : simulation output DataFrame (with add_implied_odds applied)
    top_picks       : number of players to write narratives for
    sleeper_rank_start/end : range in sim_rank to pull sleepers from
    """
    now = datetime.now().strftime("%B %d, %Y")
    top = results.head(top_picks)
    sleepers = results[
        (results["sim_rank"] >= sleeper_rank_start) &
        (results["sim_rank"] <= sleeper_rank_end)
    ].copy()

    # ── Full results table (top 25) ──
    table_rows = []
    for _, row in results.head(25).iterrows():
        edge = row.get("value_edge", None)
        edge_str = f"{edge*100:+.1f}%" if pd.notna(edge) else "--"
        table_rows.append(
            f"| {int(row['sim_rank']):>2} | {row['player_name']:<24} | "
            f"{_prob(row.get('win_prob')):>6} | "
            f"{_prob(row.get('top5_prob')):>6} | "
            f"{_prob(row.get('top10_prob')):>7} | "
            f"{_prob(row.get('top20_prob')):>7} | "
            f"{_prob(row.get('make_cut_prob')):>9} | "
            f"{row.get('odds_display', '--'):>8} | "
            f"{edge_str:>8} |"
        )
    table_header = (
        "| Rank | Player                   |    Win |  Top 5 |  Top 10 |  Top 20 | Make Cut |     Odds |    Edge |\n"
        "|------|--------------------------|--------|--------|---------|---------|----------|----------|---------|\n"
    )
    full_table = table_header + "\n".join(table_rows)

    # ── Value picks ──
    value_picks = results[results.get("value_edge", pd.Series(dtype=float)) > 0.015].head(4) \
        if "value_edge" in results.columns else pd.DataFrame()

    value_section = ""
    if not value_picks.empty:
        vlines = []
        for _, row in value_picks.iterrows():
            vlines.append(
                f"- **{row['player_name']}** -- Model: {_prob(row['win_prob'])} | "
                f"Implied: {_prob(row.get('implied_prob'))} | "
                f"Edge: {row['value_edge']*100:+.1f}% | Odds: {row.get('odds_display','N/A')}"
            )
        value_section = f"""
## Where Is the Value?

Running the model probabilities against current bookmaker implied odds reveals several mispriced players:

{chr(10).join(vlines)}

> *The "Edge" column represents the model's win probability minus the bookmaker's implied probability. Positive = model sees value.*
"""

    # ── Sleeper picks ──
    sleeper_lines = []
    for _, row in sleepers.iterrows():
        sleeper_lines.append(
            f"- **{row['player_name']}** (Model rank #{int(row['sim_rank'])}) -- "
            f"Win: {_prob(row.get('win_prob'))} | "
            f"Top-20: {_prob(row.get('top20_prob'))} | "
            f"Best Augusta: {_finish(row.get('best_finish'))} | "
            f"Odds: {row.get('odds_display','N/A')}"
        )

    # ── Top picks narratives ──
    pick_sections = []
    for rank_idx, (_, row) in enumerate(top.iterrows(), start=1):
        pick_sections.append(_player_narrative(row, rank_idx))

    # ── Assemble article ──
    article = f"""# Augusta 2026 Masters Predictions: Monte Carlo Model Results

*Published: {now} | Model: Augusta Course-Fit Score + {N_SIMULATIONS:,}-Simulation Monte Carlo*

---

## Introduction

The Masters Tournament returns to Augusta National -- arguably the most demanding course on the PGA Tour and one that rewards a very specific skill set. Unlike spray-and-pray courses, Augusta punishes poor iron play, exposes putting weaknesses on its treacherous bentgrass greens, and rewards elite ball-strikers who can navigate Amen Corner.

This analysis builds a data-driven prediction model using **SportsData.io** Golf API data (tournament projections, OWGR, and season context), combined with a Monte Carlo simulation engine to generate win probabilities, placement odds, and odds-value analysis for the 2026 Masters field.

---

## Methodology

### Data Sources
- **SportsData.io Golf v2** -- Tournament field, **PlayerTournamentProjectionStats** (fantasy / market-style signals when available), player season stats, and official world golf rankings
- **Optional: completed 2026 tournament leaderboards** -- recency-weighted **form** (finish percentiles) when `sd_season_results` is collected
- **Historical Masters leaderboards** (when available for your subscription) -- Augusta track record for each player

### Augusta Course-Fit Score

The model **blends** z-scored signals (fantasy projections, salaries, OWGR, and form when available), then applies an Augusta-specific **split** across SG-style components (emphasizing approach and putting vs around-the-green). Not all strokes gained are equal at Augusta — the table below reflects course priorities:

| Strokes Gained Component | Weight | Reasoning |
|--------------------------|--------|-----------|
| SG: Approach             | 35%    | Long iron approaches to sloped greens -- paramount |
| SG: Putting              | 28%    | Treacherous bentgrass greens, severe breaks |
| SG: Off-the-Tee          | 22%    | Distance wins on Par 5s (13, 15); accuracy less critical |
| SG: Around-the-Green     | 15%    | Recovery from pine straw and tight run-offs |

A **historical Augusta performance bonus** (×1.00-×1.08) is then applied based on each player's best finish over the last 10 years.

### Monte Carlo Simulation

The model runs **{N_SIMULATIONS:,} full-tournament simulations**. In each simulation:
1. Four rounds are sampled per player from a normal distribution (mean = Augusta-adjusted expected score, σ = historical round-to-round variance)
2. A cut is applied after Round 2 (Top 50 + ties)
3. The 4-round winner is determined
4. Win/Top-5/Top-10/Top-20 rates are accumulated across all simulations

---

## Full Results Table -- Top 25

{full_table}

> *Edge = Model Win Prob − Bookmaker Implied Prob. Positive edge = model sees value.*

---

## Top Picks -- Detailed Analysis

{chr(10).join(pick_sections)}

{value_section}

## Sleeper Picks (Model Ranks #{sleeper_rank_start}-#{sleeper_rank_end})

These players carry longer odds but show meaningful course-fit scores and Top-20 upside:

{chr(10).join(sleeper_lines) if sleeper_lines else "_No sleepers identified in this range._"}

---

## Augusta Course Fit: What The Numbers Say

Augusta is a course of extremes. The data consistently shows that players who gain strokes on **approach shots** have the highest correlation with Masters success -- the undulating greens on holes like 11, 12, and 13 demand precision from 150-220 yards. Similarly, elite putters thrive because first-putt distances are typically longer and breaks more severe than any other Tour venue.

Off-the-tee distance matters, but accuracy is secondary at Augusta compared to most courses. Pine straw is forgiving; the penalty comes from distance lost, not from punishing rough.

The model rewards **Augusta veterans** modestly -- experience navigating Amen Corner, understanding how greens run in Sunday conditions, and course management under pressure have historically been reflected in improved results over time.

---

## Conclusion

This model is one input, not an oracle. Golf is high-variance -- a hot putter or a cold snap can shuffle the leaderboard in four days. What the data does tell us is which players are best-suited for Augusta's unique demands and where sportsbooks may be mispricing the field.

The 2026 Masters promises to be one of the most competitive in years. The model's top picks are backed by elite strokes-gained profiles that align with what Augusta National historically rewards.

*Watch the approach game on Thursday -- it tells you everything about who's ready to contend.*

---

*Model built with Python (Monte Carlo simulation, SportsData.io Golf API). All probabilities are model outputs and do not constitute betting advice. Play responsibly.*

*[View the full project on GitHub](#)*
"""

    out_path = OUTPUT_DIR / "article_draft.md"
    out_path.write_text(article, encoding="utf-8")
    print(f"\n[Article] Draft saved -> {out_path}")
    print(f"  Word count ~= {len(article.split()):,}")
    return article


if __name__ == "__main__":
    # Test with dummy simulation output
    import numpy as np
    np.random.seed(42)
    n = 15
    dummy = pd.DataFrame({
        "sim_rank":           range(1, n+1),
        "player_name":        ["Scottie Scheffler", "Rory McIlroy", "Xander Schauffele",
                               "Collin Morikawa", "Jon Rahm", "Ludvig Aberg",
                               "Viktor Hovland", "Tommy Fleetwood", "Bryson DeChambeau",
                               "Patrick Cantlay", "Hideki Matsuyama", "Jordan Spieth",
                               "Justin Thomas", "Shane Lowry", "Matt Fitzpatrick"],
        "win_prob":           np.array([18, 12, 9, 8, 7, 6, 5, 4.5, 4, 3.5, 3, 2.8, 2.5, 2, 1.8]) / 100,
        "top5_prob":          np.array([52, 42, 35, 30, 28, 25, 22, 20, 18, 16, 15, 14, 13, 12, 11]) / 100,
        "top10_prob":         np.array([70, 62, 55, 50, 46, 42, 38, 36, 34, 30, 28, 26, 24, 22, 20]) / 100,
        "top20_prob":         np.array([88, 82, 76, 72, 68, 64, 60, 58, 55, 52, 49, 46, 43, 40, 38]) / 100,
        "make_cut_prob":      np.full(n, 0.88),
        "course_fit_score_adj": np.linspace(2.3, 0.8, n),
        "augusta_bonus":      [1.08, 1.04, 1.04, 1.04, 1.08, 1.00, 1.02, 1.02, 1.00, 1.02, 1.08, 1.08, 1.02, 1.02, 1.02],
        "best_finish":        [1, 2, 3, 5, 1, 20, 8, 15, 10, 7, 1, 1, 4, 20, 8],
        "augusta_appearances": [3, 11, 3, 4, 5, 2, 3, 4, 4, 5, 7, 9, 5, 5, 4],
        "sg_app":             np.linspace(1.3, 0.3, n),
        "sg_putt":            np.linspace(0.6, 0.0, n),
        "sg_ott":             np.linspace(0.9, 0.1, n),
        "odds_display":       ["-150", "+1400", "+1800", "+2000", "+2500",
                               "+2800", "+3000", "+3300", "+3500", "+4000",
                               "+4500", "+5000", "+5500", "+6000", "+6600"],
        "implied_prob":       [0.60, 0.067, 0.053, 0.048, 0.038,
                               0.034, 0.032, 0.029, 0.028, 0.024,
                               0.022, 0.020, 0.018, 0.016, 0.015],
        "value_edge":         [0.12, 0.053, 0.037, 0.032, 0.032,
                               0.026, 0.018, 0.016, 0.012, 0.011,
                               0.008, 0.008, 0.007, 0.004, 0.003],
    })
    article = generate_article(dummy)
    print(article[:500] + "...")
