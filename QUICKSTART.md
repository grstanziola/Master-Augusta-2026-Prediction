# Augusta 2026 — Quick Start

## Setup (about 5 minutes)

```bash
# 1. Install dependencies
pip install -r requirements.txt

# 2. Set up API key
cp .env.example .env
# Edit .env and set:
#   SPORTSDATA_API_KEY=...   (Golf v2 — see https://sportsdata.io/)

# 3. Launch Jupyter
jupyter notebook
```

## Run in order

| Notebook | What it does | ~Time |
|----------|----------------|-------|
| `01_data_collection.ipynb` | Pull data from **SportsData.io** Golf API → `data/raw/sd_*.csv` | 2–5 min |
| *(optional in 01)* | Set `FETCH_SEASON_RESULTS = True` for `sd_season_results_2026.csv` (many API calls; powers **form** in the skill blend) | +varies |
| `02_eda_feature_engineering.ipynb` | EDA + `build_features` → `data/processed/player_features.csv` | 1 min |
| `03_monte_carlo_simulation.ipynb` | 50,000 simulations → win probabilities | 1–2 min |
| `04_article_generation.ipynb` | Charts + Medium article draft | ~30 sec |

## Output files

```
data/processed/player_features.csv    ← Feature matrix for Notebook 03
output/
├── simulation_results.csv             ← From run_simulation (no odds)
├── simulation_results_with_odds.csv   ← After add_implied_odds in Notebook 03
├── article_draft.md
└── charts/
    ├── 00_sg_distributions.png        ← From Notebook 02 (if run)
    ├── 00_course_fit_rankings.png
    ├── 01_win_probabilities.png
    └── ...
```

## Augusta course-fit score (conceptual)

`src/features.py` builds a **multi-signal** skill score: field-z-scored **blend** of available columns (`SKILL_BLEND_WEIGHTS` in `src/config.py`) — typically fantasy projections, salaries, OWGR, and optionally **form** from season results. Synthetic `sg_*` columns split that composite using **`AUGUSTA_SG_COMPONENT_EMPHASIS`** (approach / putting / OTT vs ATG). **Historical Masters** feed an Augusta track-record bonus.

The Monte Carlo step uses **tighter round variance** for players inside the top **15** of **OWGR** when `world_rank` is present (`SIM_ELITE_WORLD_RANK_MAX`).

## Updating odds

In `notebooks/03_monte_carlo_simulation.ipynb`, edit the `current_odds` dict with real sportsbook lines before merging implied probabilities.
