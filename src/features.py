"""
features.py -- Feature engineering for Augusta 2026 prediction model.

Steps:
  1. Compute composite skill score from available SportsData.io columns
  2. Apply Augusta history bonus
  3. Merge OWGR rankings
  4. Filter to Masters field
  5. Normalize for simulation

Skill score methodology:
  SportsData.io may not expose shot-level SG. We combine multiple field-z-scored
  signals when available (see config.SKILL_BLEND_WEIGHTS):

    • form_skill — recency-weighted finishes (needs sd_season_results)
    • FantasyPointsDraftKings / FantasyPoints / salaries — market projections
    • world_rank — OWGR (inverted)

  Blended z-scores are scaled to ~SG units (SKILL_Z_SCALE). Synthetic sg_ott,
  sg_app, sg_atg, sg_putt split the composite using AUGUSTA_SG_COMPONENT_EMPHASIS
  so approach/putting/OTT are emphasized vs around-the-green at Augusta, while
  keeping sum(weight × component) = course_fit_score.
"""

import pandas as pd
import numpy as np
from typing import Optional
import re

from src.config import (
    AUGUSTA_SG_WEIGHTS,
    AUGUSTA_SG_COMPONENT_EMPHASIS,
    AUGUSTA_HISTORY_BONUS,
    RECENCY_WINDOW,
    RECENCY_DECAY_FACTOR,
    DATA_PROC_DIR,
    SKILL_BLEND_WEIGHTS,
    SKILL_BLEND_MIN_N,
)


# ── Name normalization ────────────────────────────────────────────────────────

def normalize_name(name: str) -> str:
    """Lowercase, strip, remove punctuation for fuzzy matching."""
    if not isinstance(name, str):
        return ""
    return re.sub(r"[^a-z ]", "", name.lower().strip())


def merge_on_name(left: pd.DataFrame, right: pd.DataFrame,
                  left_col: str = "player_name", right_col: str = "player_name",
                  how: str = "left") -> pd.DataFrame:
    """Merge two DataFrames by normalized player name."""
    left  = left.copy()
    right = right.copy()
    left["_key"]  = left[left_col].apply(normalize_name)
    right["_key"] = right[right_col].apply(normalize_name)
    merged = left.merge(right.drop(columns=[right_col]), on="_key", how=how, suffixes=("", "_r"))
    merged.drop(columns=["_key"], inplace=True)
    return merged


# ── Composite Skill Score ─────────────────────────────────────────────────────

# Fallback single-signal order if multi-signal blend has nothing to use
_SKILL_CANDIDATES = [
    ("form_skill",              +1, "recency-weighted 2026 season form"),
    ("FantasyPointsDraftKings", +1, "DraftKings fantasy projection"),
    ("FantasyPoints",           +1, "generic fantasy projection"),
    ("DraftKingsSalary",        +1, "DraftKings salary tier"),
    ("FanDuelSalary",           +1, "FanDuel salary tier"),
    ("WorldGolfRank",           -1, "OWGR rank (inverted)"),
    ("world_rank",              -1, "world rank (inverted)"),
]

# Recent form parameters
_FORM_N_RECENT = 8    # events used in the recency window
_FORM_DECAY    = 0.82 # weight multiplier per event further back (most recent = 1.0)


# ── Recent Form Computation ───────────────────────────────────────────────────

def compute_recent_form(season_results: pd.DataFrame,
                        n_recent: int = _FORM_N_RECENT,
                        decay: float = _FORM_DECAY) -> pd.DataFrame:
    """
    Compute per-player form score from 2026 PGA Tour season results.

    Method:
      1. Per event, normalise each player's finish as a percentile:
           finish_pct = Rank / field_size   (0 → won outright, 1 → last place)
         Players who missed the cut get finish_pct = 1.0.
      2. Sort each player's events by date (most recent first).
      3. Take up to `n_recent` events; apply exponential decay weights.
      4. form_skill = 1 - weighted_avg_finish_pct  (higher = better)

    Returns one row per player with columns:
      player_name, form_skill, events_played, make_cut_rate,
      top10_rate, avg_finish, form_events_used
    """
    if season_results is None or season_results.empty:
        return pd.DataFrame()

    df = season_results.copy()

    # Identify required columns
    rank_col   = next((c for c in ["Rank", "Position", "finish_position"] if c in df.columns), None)
    cut_col    = next((c for c in ["MadeCut", "made_cut", "MadeCutDidNotFinish"] if c in df.columns), None)
    date_col   = "event_end_date"
    tid_col    = "TournamentID_event"
    name_col   = "player_name"

    if rank_col is None or name_col not in df.columns:
        print("  Warning: season_results missing Rank or player_name — skipping form computation.")
        return pd.DataFrame()

    df[rank_col] = pd.to_numeric(df[rank_col], errors="coerce")
    df[date_col] = pd.to_datetime(df[date_col], errors="coerce")

    # ── Field size per tournament (for percentile normalisation) ──
    field_sizes = (
        df[df[rank_col].notna()]
        .groupby(tid_col)[rank_col]
        .count()
        .rename("field_size")
    )
    df = df.join(field_sizes, on=tid_col)

    # ── Finish percentile ──
    # Missed cut → percentile = 1.0 (worst)
    if cut_col:
        missed = ~df[cut_col].astype(bool)
        df["finish_pct"] = np.where(
            missed,
            1.0,
            (df[rank_col] / df["field_size"]).clip(0, 1)
        )
    else:
        df["finish_pct"] = (df[rank_col] / df["field_size"]).clip(0, 1).fillna(1.0)

    # ── Top-10 flag ──
    df["is_top10"] = (df[rank_col] <= 10).astype(float)

    # ── Aggregate per player ──
    records = []
    for player, group in df.groupby(name_col):
        # Sort by event date, most recent first
        group = group.sort_values(date_col, ascending=False).head(n_recent).reset_index(drop=True)

        n = len(group)
        weights = np.array([decay ** i for i in range(n)])
        weights /= weights.sum()

        w_finish_pct = float(np.dot(group["finish_pct"].fillna(1.0), weights))

        events_total = len(df[df[name_col] == player])
        made_cut_n   = int(df[(df[name_col] == player) & (df[cut_col].astype(bool))][cut_col].count()) \
                       if cut_col else n
        top10_n      = int((df[df[name_col] == player][rank_col] <= 10).sum())

        records.append({
            "player_name":      player,
            "form_skill":       round(1.0 - w_finish_pct, 4),   # higher = better
            "events_played":    events_total,
            "make_cut_rate":    round(made_cut_n / max(events_total, 1), 3),
            "top10_rate":       round(top10_n    / max(events_total, 1), 3),
            "avg_finish":       round(float(df[df[name_col] == player][rank_col].mean()), 1),
            "form_events_used": n,
        })

    form_df = pd.DataFrame(records)
    print(f"  Recent form computed: {len(form_df)} players  "
          f"(window={n_recent} events, decay={decay})")
    return form_df

# Scale blended z-score to approximate strokes-gained range.
_SKILL_Z_SCALE = 0.5


def _field_zscore(series: pd.Series, direction: int) -> pd.Series:
    """Z-score within field; direction -1 flips (e.g. lower OWGR = better)."""
    vals = pd.to_numeric(series, errors="coerce")
    mu, std = vals.mean(), vals.std()
    if std == 0 or pd.isna(std):
        return pd.Series(0.0, index=series.index)
    z = (vals - mu) / std * direction
    return z.fillna(0.0)


def _multi_signal_blend(df: pd.DataFrame) -> tuple[pd.Series, list[str]]:
    """
    Weighted average of z-scores for each signal in SKILL_BLEND_WEIGHTS that
    exists in df with enough variance. Weights renormalized over active signals.
    """
    active_labels: list[str] = []
    weighted_parts: list[tuple[pd.Series, float]] = []

    for col, w in SKILL_BLEND_WEIGHTS.items():
        if col not in df.columns:
            continue
        vals = pd.to_numeric(df[col], errors="coerce")
        if vals.notna().sum() < SKILL_BLEND_MIN_N:
            continue
        direction = -1 if col in ("world_rank", "WorldGolfRank", "Rank") else 1
        z = _field_zscore(vals, direction)
        if float(z.abs().sum()) < 1e-9:
            continue
        weighted_parts.append((z, w))
        active_labels.append(col)

    if not weighted_parts:
        return pd.Series(0.0, index=df.index), []

    wsum = sum(w for _, w in weighted_parts)
    blended = sum(z * (w / wsum) for z, w in weighted_parts)
    print(f"  Skill blend: signals={active_labels}")
    return blended, active_labels


def _single_signal_fallback(df: pd.DataFrame) -> tuple[pd.Series, str]:
    """First usable column from _SKILL_CANDIDATES (legacy behaviour)."""
    for col, direction, label in _SKILL_CANDIDATES:
        if col not in df.columns:
            continue
        vals = pd.to_numeric(df[col], errors="coerce")
        if vals.notna().sum() > 5 and (vals != 0).sum() > 5:
            z = _field_zscore(vals, direction)
            print(f"  Skill signal (fallback): {label}  col={col}")
            return z, label
    return pd.Series(0.0, index=df.index), "none"


def _apply_augusta_sg_split(df: pd.DataFrame) -> pd.DataFrame:
    """
    Split composite course_fit_score into four SG columns such that
    sum_k AUGUSTA_SG_WEIGHTS[k] * sg_k = course_fit_score (Augusta emphasis).
    """
    C = df["course_fit_score"]
    w = AUGUSTA_SG_WEIGHTS
    f = AUGUSTA_SG_COMPONENT_EMPHASIS
    denom = sum(w[k] * f[k] for k in w)
    for k in ["sg_ott", "sg_app", "sg_atg", "sg_putt"]:
        df[k] = C * f[k] / denom
    df["sg_total"] = df["sg_ott"] + df["sg_app"] + df["sg_atg"] + df["sg_putt"]
    return df


def compute_skill_score(stats_df: pd.DataFrame) -> pd.DataFrame:
    """
    Derive course_fit_score and SG columns from available data.

    Primary: multi-signal z-score blend (form, fantasy, salaries, OWGR) using
    SKILL_BLEND_WEIGHTS. Fallback: first available column from _SKILL_CANDIDATES.

    SG components use AUGUSTA_SG_COMPONENT_EMPHASIS so approach/putting/OTT are
    tilted vs ATG while preserving the weighted sum = course_fit_score.
    """
    df = stats_df.copy()

    blended, used = _multi_signal_blend(df)
    if not used:
        blended, _ = _single_signal_fallback(df)

    if float(blended.abs().sum()) < 1e-12:
        print("  Warning: No usable skill column found — course_fit_score set to 0 for all players.")
        df["course_fit_score"] = 0.0
    else:
        df["course_fit_score"] = (blended * _SKILL_Z_SCALE)

    df = _apply_augusta_sg_split(df)

    return df


# ── Augusta Course-Fit Score (kept for compatibility) ─────────────────────────

def compute_course_fit_score(df: pd.DataFrame,
                              weights: dict = AUGUSTA_SG_WEIGHTS) -> pd.DataFrame:
    """
    Weighted sum of SG components. When all sg_* = course_fit_score (as set by
    compute_skill_score), this is a no-op: weighted sum = course_fit_score.
    Kept so callers that use it directly still work.
    """
    df = df.copy()
    sg_cols = list(weights.keys())
    for c in sg_cols:
        if c not in df.columns:
            df[c] = 0.0
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)

    df["course_fit_score"] = sum(df[col] * w for col, w in weights.items())
    return df


# ── Historical Augusta Performance Bonus ──────────────────────────────────────

def build_augusta_history(history_df: pd.DataFrame) -> pd.DataFrame:
    """
    From Masters results, classify each player's best finish and assign
    the Augusta multiplier from AUGUSTA_HISTORY_BONUS.

    Recognises column names: Rank, finish_position, position, pos, fin, finish, place.
    """
    df = history_df.copy()

    pos_col = next(
        (c for c in ["Rank", "finish_position", "position", "pos", "fin", "finish", "place"]
         if c in df.columns),
        None
    )

    if pos_col is None:
        print("  Warning: No finish position column found in history. Skipping bonus.")
        return pd.DataFrame(columns=["player_name", "augusta_bonus",
                                     "best_finish", "augusta_appearances"])

    df[pos_col] = pd.to_numeric(df[pos_col], errors="coerce")

    history_agg = (
        df.groupby("player_name")
        .agg(
            best_finish        = (pos_col, "min"),
            augusta_appearances = (pos_col, "count"),
        )
        .reset_index()
    )

    def assign_bonus(row):
        pos = row["best_finish"]
        if pd.isna(pos):
            return AUGUSTA_HISTORY_BONUS["no_history"]
        elif pos == 1:
            return AUGUSTA_HISTORY_BONUS["champion"]
        elif pos <= 5:
            return AUGUSTA_HISTORY_BONUS["top_5"]
        elif pos <= 10:
            return AUGUSTA_HISTORY_BONUS["top_10"]
        elif pos <= 20:
            return AUGUSTA_HISTORY_BONUS["top_20"]
        else:
            return AUGUSTA_HISTORY_BONUS["made_cut"]

    history_agg["augusta_bonus"] = history_agg.apply(assign_bonus, axis=1)
    return history_agg


def apply_augusta_bonus(df: pd.DataFrame, history_agg: pd.DataFrame) -> pd.DataFrame:
    """Merge augusta_bonus into main player DataFrame."""
    df = merge_on_name(df, history_agg[["player_name", "augusta_bonus",
                                        "best_finish", "augusta_appearances"]])
    df["augusta_bonus"]       = df["augusta_bonus"].fillna(AUGUSTA_HISTORY_BONUS["no_history"])
    df["best_finish"]         = df["best_finish"].fillna(999)
    df["augusta_appearances"] = df["augusta_appearances"].fillna(0)
    df["course_fit_score_adj"] = df["course_fit_score"] * df["augusta_bonus"]
    return df


# ── Recency Weighting (kept for future use) ───────────────────────────────────

def apply_recency_weights(event_level_df: pd.DataFrame,
                           player_col: str = "player_name",
                           sg_cols: list = None,
                           event_date_col: str = "event_date") -> pd.DataFrame:
    """
    Recency-weighted average of SG columns over the last RECENCY_WINDOW events.
    Useful if event-level round data becomes available.
    """
    if sg_cols is None:
        sg_cols = ["sg_ott", "sg_app", "sg_atg", "sg_putt"]

    df = event_level_df.copy()
    df[event_date_col] = pd.to_datetime(df[event_date_col], errors="coerce")
    df = df.sort_values([player_col, event_date_col], ascending=[True, False])

    results = []
    for player, group in df.groupby(player_col):
        group = group.head(RECENCY_WINDOW).reset_index(drop=True)
        weights = np.array([RECENCY_DECAY_FACTOR ** i for i in range(len(group))])
        weights /= weights.sum()

        row = {player_col: player}
        for col in sg_cols:
            if col in group.columns:
                vals = pd.to_numeric(group[col], errors="coerce").fillna(0)
                row[f"{col}_recency"] = float(np.dot(vals, weights))
        results.append(row)

    return pd.DataFrame(results)


# ── Full Feature Pipeline ─────────────────────────────────────────────────────

def build_features(sd_stats: pd.DataFrame,
                   sd_rankings: pd.DataFrame,
                   history_df: Optional[pd.DataFrame],
                   sd_field: Optional[pd.DataFrame] = None,
                   sd_projections: Optional[pd.DataFrame] = None,
                   sd_season_results: Optional[pd.DataFrame] = None) -> pd.DataFrame:
    """
    Master feature engineering function.

    Inputs:
      sd_stats          -- PlayerSeasonStats (OWGR points; fallback)
      sd_rankings       -- OWGR rankings
      history_df        -- historical Masters leaderboards (Augusta bonus)
      sd_field          -- Masters field; output filtered to this if provided
      sd_projections    -- PlayerTournamentProjectionStats (DFS projections)
      sd_season_results -- All completed 2026 PGA Tour events (best skill source)

    Skill source priority (highest wins):
      1. form_skill  — recency-weighted 2026 season finish percentile
      2. FantasyPointsDraftKings  — tournament DFS projection
      3. DraftKingsSalary / FanDuelSalary
      4. WorldGolfRank (inverted)

    Returns one row per player with:
      player_name, world_rank,
      sg_ott, sg_app, sg_atg, sg_putt, sg_total,
      course_fit_score, course_fit_score_adj,
      augusta_bonus, best_finish, augusta_appearances,
      form_skill, events_played, make_cut_rate, top10_rate, avg_finish,
      stat_source
    """
    print("[Features] Building player feature matrix...")

    # ── 1. Choose base stat source ──
    if sd_projections is not None and not sd_projections.empty:
        stat_source_df = sd_projections.copy()
        source_label   = "projections"
        print("  Base stats: PlayerTournamentProjectionStats")
    else:
        stat_source_df = sd_stats.copy()
        source_label   = "season_stats"
        print("  Base stats: PlayerSeasonStats (projections unavailable)")

    # ── 2. Compute recent form and merge as top-priority skill signal ──
    if sd_season_results is not None and not sd_season_results.empty:
        form_df = compute_recent_form(sd_season_results)
        if not form_df.empty:
            stat_source_df = merge_on_name(stat_source_df, form_df, how="left")
            source_label += "+form"
    else:
        print("  Recent form: not available (sd_season_results not provided)")

    # OWGR before compute_skill_score so world_rank enters the multi-signal blend
    if sd_rankings is not None and not sd_rankings.empty:
        rank_cols = ["player_name"]
        for c in ["world_rank", "WorldGolfRank", "Rank",
                  "OfficialWorldGolfRanking", "WorldGolfRanking"]:
            if c in sd_rankings.columns and c not in rank_cols:
                rank_cols.append(c)
                break
        if len(rank_cols) > 1:
            stat_source_df = merge_on_name(stat_source_df, sd_rankings[rank_cols], how="left")
            for c in ["WorldGolfRank", "Rank", "OfficialWorldGolfRanking"]:
                if c in stat_source_df.columns and "world_rank" not in stat_source_df.columns:
                    stat_source_df.rename(columns={c: "world_rank"}, inplace=True)

    df = compute_skill_score(stat_source_df)
    df["stat_source"] = source_label

    # Keep form columns in output if present
    for col in ["form_skill", "events_played", "make_cut_rate", "top10_rate",
                "avg_finish", "form_events_used"]:
        if col in stat_source_df.columns and col not in df.columns:
            df[col] = stat_source_df[col].values

    if "player_name" not in df.columns:
        raise ValueError("Stat source DataFrame must have a 'player_name' column.")

    # Ensure world_rank on output for simulation variance (elite SD by OWGR)
    if sd_rankings is not None and not sd_rankings.empty and "world_rank" not in df.columns:
        rank_cols = ["player_name"]
        for c in ["world_rank", "WorldGolfRank", "Rank",
                  "OfficialWorldGolfRanking", "WorldGolfRanking"]:
            if c in sd_rankings.columns and c not in rank_cols:
                rank_cols.append(c)
                break
        if len(rank_cols) > 1:
            df = merge_on_name(df, sd_rankings[rank_cols], how="left")
            for c in ["WorldGolfRank", "Rank", "OfficialWorldGolfRanking"]:
                if c in df.columns and "world_rank" not in df.columns:
                    df.rename(columns={c: "world_rank"}, inplace=True)

    # ── 3. Augusta history bonus ──
    if history_df is not None and not history_df.empty:
        history_agg = build_augusta_history(history_df)
        if not history_agg.empty:
            df = apply_augusta_bonus(df, history_agg)
            n_with_history = (df["augusta_appearances"] > 0).sum()
            print(f"  Augusta history applied: {n_with_history} players with prior results")
        else:
            df["augusta_bonus"]        = AUGUSTA_HISTORY_BONUS["no_history"]
            df["best_finish"]          = 999
            df["augusta_appearances"]  = 0
            df["course_fit_score_adj"] = df["course_fit_score"] * df["augusta_bonus"]
    else:
        df["augusta_bonus"]        = AUGUSTA_HISTORY_BONUS["no_history"]
        df["best_finish"]          = 999
        df["augusta_appearances"]  = 0
        df["course_fit_score_adj"] = df["course_fit_score"] * df["augusta_bonus"]

    # ── 4. Filter to Masters field ──
    if sd_field is not None and not sd_field.empty and "player_name" in sd_field.columns:
        field_keys = sd_field["player_name"].apply(normalize_name).tolist()
        df["_key"] = df["player_name"].apply(normalize_name)
        df = df[df["_key"].isin(field_keys)].drop(columns=["_key"])
        print(f"  Filtered to Masters field: {len(df)} players")

    # ── 5. Rank by adjusted course-fit score ──
    df = df.sort_values("course_fit_score_adj", ascending=False).reset_index(drop=True)
    df.index += 1
    df.insert(0, "model_rank", df.index)

    # ── 6. Save ──
    out_path = DATA_PROC_DIR / "player_features.csv"
    df.to_csv(out_path, index=False)
    print(f"  Saved -> {out_path} ({len(df)} players)")

    return df


if __name__ == "__main__":
    # Need >= SKILL_BLEND_MIN_N rows for multi-signal blend (or use full pipeline data).
    names = [
        "Scottie Scheffler", "Rory McIlroy", "Xander Schauffele", "Collin Morikawa", "Ludvig Aberg",
        "Jon Rahm", "Viktor Hovland", "Tommy Fleetwood", "Patrick Cantlay", "Hideki Matsuyama",
    ]
    dummy = pd.DataFrame({
        "player_name": names,
        "FantasyPointsDraftKings": [112.4, 108.1, 99.3, 97.8, 95.2, 94.0, 93.0, 92.0, 91.0, 90.0],
        "FantasyPoints":           [92.0, 90.0, 85.0, 83.0, 80.0, 79.0, 78.0, 77.0, 76.0, 75.0],
        "DraftKingsSalary":        [12000, 10500, 9800, 9200, 8800, 8700, 8600, 8500, 8400, 8300],
        "FanDuelSalary":           [11000, 10200, 9500, 9000, 8600, 8500, 8400, 8300, 8200, 8100],
        "world_rank":              [2.0, 3.0, 8.0, 12.0, 15.0, 18.0, 20.0, 22.0, 25.0, 28.0],
    })
    result = compute_skill_score(dummy)
    print(result[["player_name", "course_fit_score", "sg_app", "sg_putt", "sg_ott", "sg_atg"]])
