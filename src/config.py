"""
config.py -- Central configuration for Augusta 2026 Prediction project.
All Augusta-specific weights, simulation parameters, and API settings live here.
"""

import os
from dotenv import load_dotenv

load_dotenv()

# ── API Keys ────────────────────────────────────────────────────────────────
SPORTSDATA_API_KEY = os.getenv("SPORTSDATA_API_KEY", "")

SPORTSDATA_BASE_URL = "https://api.sportsdata.io/golf/v2"

# ── Simulation Parameters ────────────────────────────────────────────────────
N_SIMULATIONS      = 50_000   # Monte Carlo iterations
RANDOM_SEED        = 2026     # Reproducibility
ROUNDS_PER_TOURNEY = 4
CUT_POSITION       = 50       # Top 50 + ties make the cut at Augusta

# ── Recency Weighting ────────────────────────────────────────────────────────
# Last N tournaments used for SG calculation, with exponential decay
RECENCY_WINDOW       = 24      # events considered
RECENCY_DECAY_FACTOR = 0.90    # each event back is worth 90% of the previous

# ── Augusta Course-Fit Weights ────────────────────────────────────────────────
# How much each strokes-gained component contributes to Augusta scoring.
# Weights must sum to 1.0.
# Augusta rewards elite iron play, exceptional putting, and raw distance.
AUGUSTA_SG_WEIGHTS = {
    "sg_app":  0.35,   # Approach: Amen Corner, long iron approaches are paramount
    "sg_putt": 0.28,   # Putting: treacherous bent-grass greens with severe slopes
    "sg_ott":  0.22,   # Off-the-Tee: Par 5s reward distance (13, 15); accuracy less critical
    "sg_atg":  0.15,   # Around-the-Green: recovery from pine straw, tight chipping areas
}

# Relative emphasis when splitting composite course_fit_score into four SG columns.
# sum_i AUGUSTA_SG_WEIGHTS[k] * AUGUSTA_SG_COMPONENT_EMPHASIS[k] is the denominator; preserves
# weighted sum = course_fit_score while tilting components toward approach/putting/OTT vs ATG.
AUGUSTA_SG_COMPONENT_EMPHASIS = {
    "sg_app":  1.14,   # iron play / second shots — primary at Augusta
    "sg_putt": 1.08,   # bentgrass greens
    "sg_ott":  1.05,   # par-5 length
    "sg_atg":  0.88,   # slightly down-weighted vs other majors (still in blend)
}

# Multi-signal skill blend (relative weights). Only columns present with enough variance are used;
# weights are renormalized over the active set. Higher = more influence when available.
# Aligns with research: form + market projections + overall skill (OWGR).
SKILL_BLEND_WEIGHTS = {
    "form_skill":              0.28,   # recency-weighted finishes (when sd_season_results provided)
    "FantasyPointsDraftKings": 0.30,   # tournament DFS — strong market signal
    "FantasyPoints":           0.10,
    "DraftKingsSalary":        0.14,
    "FanDuelSalary":           0.06,
    "world_rank":              0.12,   # inverted: lower rank number = better
}

# Minimum non-null count to include a signal in the blend
SKILL_BLEND_MIN_N = 8

# Simulation: use OWGR for elite round variance (fallback: model_rank) if available
SIM_ELITE_WORLD_RANK_MAX = 15

# ── Historical Augusta Performance Bonus ─────────────────────────────────────
# Multiplier applied to a player's Augusta Course-Fit Score based on track record.
# Captures intangibles: course management, "Augusta experience".
AUGUSTA_HISTORY_BONUS = {
    "champion":       1.08,   # past Masters winner
    "top_5":          1.04,
    "top_10":         1.02,
    "top_20":         1.00,
    "made_cut":       0.99,
    "missed_cut":     0.97,
    "no_history":     0.98,   # first-timers get slight penalty
}

# ── Round-Score Standard Deviation (in strokes) ──────────────────────────────
# Augusta scoring is tighter than average tour events due to course difficulty.
ROUND_SCORE_STD_BASE     = 3.2   # baseline round-to-round SD in strokes
ROUND_SCORE_STD_ELITE    = 2.7   # SD for top-10 world-ranked players
FIELD_SIZE_EXPECTED      = 88    # typical Masters field size

# ── Augusta Scoring Baseline ──────────────────────────────────────────────────
# Expected scoring average relative to par for a typical Masters field.
# Augusta par = 72. Average winner is ~-12 to -18 under over 4 rounds.
PAR                      = 72
EXPECTED_WINNER_SCORE    = -14   # historical winning score relative to par
FIELD_AVERAGE_SCORE_RPAR = 2.5   # average player finishes ~+2.5/round above par

# ── Output Paths ─────────────────────────────────────────────────────────────
import pathlib
ROOT_DIR        = pathlib.Path(__file__).parent.parent
DATA_RAW_DIR    = ROOT_DIR / "data" / "raw"
DATA_PROC_DIR   = ROOT_DIR / "data" / "processed"
OUTPUT_DIR      = ROOT_DIR / "output"
CHARTS_DIR      = OUTPUT_DIR / "charts"

for d in [DATA_RAW_DIR, DATA_PROC_DIR, OUTPUT_DIR, CHARTS_DIR]:
    d.mkdir(parents=True, exist_ok=True)
