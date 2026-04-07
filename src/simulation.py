"""
simulation.py -- Monte Carlo simulation engine for Augusta 2026.

Methodology:
  For each of N_SIMULATIONS iterations:
    1. For each player in the field, sample 4 round scores from a normal
       distribution parameterized by their Augusta-adjusted skill score.
    2. Apply a cut: bottom half of field is eliminated after round 2.
    3. Sum 4-round scores to get tournament total.
    4. Determine winner (lowest total).
    5. Track finishing positions for win%, top-5%, top-10%, top-20%.

Round score model:
  Mean  = PAR + FIELD_AVERAGE_SCORE_RPAR - player_skill_advantage
  Sigma = ROUND_SCORE_STD (lower for elite players)

  player_skill_advantage is derived from course_fit_score_adj, scaled so that
  the #1 player is expected to shoot ~-3.5/round (~= -14 for the week).
"""

import numpy as np
import pandas as pd
from tqdm import tqdm

from src.config import (
    N_SIMULATIONS, RANDOM_SEED, ROUNDS_PER_TOURNEY,
    PAR, FIELD_AVERAGE_SCORE_RPAR,
    ROUND_SCORE_STD_BASE, ROUND_SCORE_STD_ELITE,
    CUT_POSITION, DATA_PROC_DIR, OUTPUT_DIR,
    SIM_ELITE_WORLD_RANK_MAX,
)


# ── Skill -> Expected Round Score ─────────────────────────────────────────────

SKILL_TO_STROKES_SCALE = 2.8
"""
Converts course_fit_score_adj (in SG units) to round-score advantage in strokes.
SG = 1.0 ~= 1 stroke gained per round vs. field average.
Scale > 1 because Augusta amplifies elite skill differences.
"""


def compute_player_params(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add simulation parameters to each player:
      - expected_round_score : mean round score (in shots, not relative to par)
      - round_score_std      : per-round standard deviation
    """
    df = df.copy()
    skill = df["course_fit_score_adj"].fillna(0.0)

    # Field-average expected score per round
    field_avg_score = PAR + FIELD_AVERAGE_SCORE_RPAR

    # Player's expected score = field avg minus their skill advantage
    df["expected_round_score"] = field_avg_score - (skill * SKILL_TO_STROKES_SCALE)

    # Elite players (top OWGR or top of ordered field) — tighter round-to-round variance
    wr = None
    if "world_rank" in df.columns:
        wr = pd.to_numeric(df["world_rank"], errors="coerce")
    if wr is not None and wr.notna().any():
        elite = wr <= SIM_ELITE_WORLD_RANK_MAX
    else:
        # Fallback: first rows after sort by skill are usually best players
        elite = df.index < SIM_ELITE_WORLD_RANK_MAX
    df["round_score_std"] = np.where(elite, ROUND_SCORE_STD_ELITE, ROUND_SCORE_STD_BASE)

    return df


# ── Monte Carlo Engine ────────────────────────────────────────────────────────

def run_simulation(df: pd.DataFrame,
                   n_sims: int = N_SIMULATIONS,
                   seed: int = RANDOM_SEED) -> pd.DataFrame:
    """
    Run Monte Carlo simulation and return a DataFrame with:
      player_name, win_prob, top5_prob, top10_prob, top20_prob,
      avg_finish, median_finish, expected_total_score, make_cut_prob

    df must contain: player_name, expected_round_score, round_score_std
    """
    rng = np.random.default_rng(seed)
    n_players = len(df)

    df = df.reset_index(drop=True)
    params = compute_player_params(df)

    mu    = params["expected_round_score"].values          # shape: (n_players,)
    sigma = params["round_score_std"].values               # shape: (n_players,)

    # Counters
    wins      = np.zeros(n_players, dtype=np.int32)
    top5s     = np.zeros(n_players, dtype=np.int32)
    top10s    = np.zeros(n_players, dtype=np.int32)
    top20s    = np.zeros(n_players, dtype=np.int32)
    cut_made  = np.zeros(n_players, dtype=np.int32)
    finish_sum = np.zeros(n_players, dtype=np.float64)
    score_sum  = np.zeros(n_players, dtype=np.float64)

    print(f"\n[Simulation] Running {n_sims:,} Monte Carlo simulations...")
    print(f"  Field size : {n_players} players")
    print(f"  Cut position: Top {CUT_POSITION}")

    for _ in tqdm(range(n_sims), desc="Simulating", unit="sim"):
        # Sample 4 rounds for all players at once -> shape (n_players, 4)
        rounds = rng.normal(loc=mu[:, None], scale=sigma[:, None], size=(n_players, 4))
        rounds = np.round(rounds).astype(int)

        # ── Cut after round 2 ──
        r1r2_totals = rounds[:, 0] + rounds[:, 1]
        cut_line_idx = min(CUT_POSITION, n_players - 1)
        sorted_r2    = np.sort(r1r2_totals)
        cut_score    = sorted_r2[cut_line_idx]

        survived_cut = r1r2_totals <= cut_score
        cut_made    += survived_cut.astype(int)

        # ── 4-round total (DNF = large penalty for missed cut) ──
        totals = np.where(
            survived_cut,
            rounds.sum(axis=1),
            rounds[:, 0:2].sum(axis=1) + 9999
        )
        score_sum += np.where(survived_cut, totals, 0)

        # ── Rank players this simulation ──
        # argsort twice to get ranks (0-indexed)
        order = np.argsort(totals)
        ranks = np.empty_like(order)
        ranks[order] = np.arange(n_players)
        ranks += 1  # 1-indexed

        finish_sum += np.where(survived_cut, ranks, n_players)

        wins[ranks  == 1] += 1
        top5s[ranks <= 5] += 1
        top10s[ranks <= 10] += 1
        top20s[ranks <= 20] += 1

    # ── Compile results ──
    results = df[["player_name"]].copy()

    # Add key input features for reference
    for col in ["course_fit_score", "course_fit_score_adj", "augusta_bonus",
                "best_finish", "augusta_appearances", "world_rank",
                "sg_ott", "sg_app", "sg_atg", "sg_putt", "sg_total",
                "expected_round_score"]:
        if col in params.columns:
            results[col] = params[col].values

    # Probabilities
    results["win_prob"]      = wins      / n_sims
    results["top5_prob"]     = top5s     / n_sims
    results["top10_prob"]    = top10s    / n_sims
    results["top20_prob"]    = top20s    / n_sims
    results["make_cut_prob"] = cut_made  / n_sims

    # Expected stats
    made_cut_count = np.maximum(cut_made, 1)
    results["avg_finish"]    = finish_sum / n_sims
    results["expected_score_vs_par"] = (
        (score_sum / made_cut_count) - (PAR * ROUNDS_PER_TOURNEY)
    )

    results = results.sort_values("win_prob", ascending=False).reset_index(drop=True)
    results.index += 1
    results.insert(0, "sim_rank", results.index)

    # Save
    out_path = OUTPUT_DIR / "simulation_results.csv"
    results.to_csv(out_path, index=False)
    print(f"\n  Results saved -> {out_path}")
    print(f"\n{'='*55}")
    print(f"  TOP 10 -- Augusta 2026 Predicted Winners")
    print(f"{'='*55}")
    top10 = results.head(10)
    for _, row in top10.iterrows():
        print(f"  {int(row['sim_rank']):>2}. {row['player_name']:<25} "
              f"Win: {row['win_prob']*100:5.1f}%  "
              f"Top-5: {row['top5_prob']*100:5.1f}%  "
              f"Top-10: {row['top10_prob']*100:5.1f}%")
    print(f"{'='*55}\n")

    return results


# ── Odds Comparison ───────────────────────────────────────────────────────────

def add_implied_odds(results: pd.DataFrame,
                     odds_dict: dict = None) -> pd.DataFrame:
    """
    Add sportsbook implied probability and value flag.

    odds_dict: {player_name: american_odds}
      e.g. {"Scottie Scheffler": -200, "Rory McIlroy": +1200}

    If no odds_dict provided, uses placeholder values for top players.
    """
    if odds_dict is None:
        # Placeholder -- replace with actual odds from your source
        # Format: American odds (negative = favorite, positive = underdog)
        odds_dict = {
            "Scottie Scheffler":   -150,
            "Rory McIlroy":       +1400,
            "Xander Schauffele":  +1800,
            "Collin Morikawa":    +2000,
            "Jon Rahm":           +2500,
            "Ludvig Aberg":       +2800,
            "Viktor Hovland":     +3000,
            "Tommy Fleetwood":    +3300,
            "Bryson DeChambeau":  +3500,
            "Patrick Cantlay":    +4000,
            "Hideki Matsuyama":   +4500,
            "Jordan Spieth":      +5000,
            "Justin Thomas":      +5500,
            "Shane Lowry":        +6000,
            "Matt Fitzpatrick":   +6600,
            "Wyndham Clark":      +7000,
        }

    def american_to_implied(odds: float) -> float:
        """Convert American odds to implied probability."""
        if odds < 0:
            return (-odds) / (-odds + 100)
        else:
            return 100 / (odds + 100)

    odds_df = pd.DataFrame([
        {"player_name": name, "american_odds": odds,
         "implied_prob": american_to_implied(odds)}
        for name, odds in odds_dict.items()
    ])

    df = results.merge(odds_df, on="player_name", how="left")

    # Value = model win_prob - bookmaker implied_prob (positive = value bet)
    df["value_edge"] = df["win_prob"] - df["implied_prob"]

    # Format odds for display
    def format_odds(o):
        if pd.isna(o):
            return "N/A"
        return f"+{int(o)}" if o > 0 else str(int(o))

    df["odds_display"] = df["american_odds"].apply(format_odds)

    return df


if __name__ == "__main__":
    # Smoke test with dummy data
    dummy = pd.DataFrame({
        "player_name":          ["Scheffler", "McIlroy", "Schauffele", "Morikawa", "Hovland"],
        "course_fit_score":     [2.1, 1.8, 1.5, 1.4, 1.2],
        "course_fit_score_adj": [2.27, 1.87, 1.57, 1.46, 1.21],
        "augusta_bonus":        [1.08, 1.04, 1.04, 1.04, 1.02],
        "best_finish":          [1, 2, 3, 5, 8],
        "augusta_appearances":  [3, 10, 3, 4, 3],
        "sg_ott":               [0.8,  0.5, 0.6, 0.5, 0.9],
        "sg_app":               [1.2,  0.9, 0.7, 1.0, 0.7],
        "sg_atg":               [0.3,  0.2, 0.4, 0.2, 0.1],
        "sg_putt":              [0.1,  0.6, 0.3, 0.4, 0.1],
        "sg_total":             [2.4,  2.2, 2.0, 2.1, 1.8],
    })
    sim_results = run_simulation(dummy, n_sims=10_000)
    final = add_implied_odds(sim_results)
    print(final[["player_name", "win_prob", "implied_prob", "value_edge", "odds_display"]].head())
