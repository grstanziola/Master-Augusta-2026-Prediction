"""
data_collection.py -- Fetch player data from SportsData.io Golf API.

SportsData.io endpoints used:
  /Tournaments/{season}              -> tournament schedule (discover Masters ID)
  /Leaderboard/{tournamentid}        -> tournament leaderboard / field
  /PlayerSeasonStats/{season}        -> season stats (GIR, driving, putts, etc.)
  /Rankings/{season}                 -> Official World Golf Rankings
  /Players                           -> all player biographical info

Auth: Ocp-Apim-Subscription-Key header (or ?key= query param on some tiers).
Base URL: https://api.sportsdata.io/golf/v2/json/
"""

import requests
import pandas as pd
import json
import time
from pathlib import Path
from typing import Optional

from src.config import (
    SPORTSDATA_API_KEY,
    SPORTSDATA_BASE_URL,
    DATA_RAW_DIR,
)


# ── Helpers ──────────────────────────────────────────────────────────────────

def _get(url: str, api_key: str, params: dict = None, source: str = "SportsData", retries: int = 3) -> dict | list:
    """GET with Ocp-Apim-Subscription-Key header, retry logic, and informative errors."""
    headers = {"Ocp-Apim-Subscription-Key": api_key}
    for attempt in range(retries):
        try:
            resp = requests.get(url, headers=headers, params=params or {}, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except requests.exceptions.HTTPError as e:
            print(f"[{source}] HTTP {resp.status_code} -- {url}")
            if resp.status_code == 401:
                raise ValueError("Invalid SPORTSDATA_API_KEY. Check your .env file.") from e
            if resp.status_code == 404:
                raise ValueError(f"Endpoint not found: {url}") from e
        except requests.exceptions.ConnectionError:
            print(f"[{source}] Connection error (attempt {attempt+1}/{retries})")
            time.sleep(2 ** attempt)
        except Exception as e:
            print(f"[{source}] Unexpected error: {e}")
            raise
    raise RuntimeError(f"[{source}] Failed after {retries} attempts: {url}")


def _save(data: dict | list | pd.DataFrame, filename: str) -> Path:
    """Save data to data/raw/ directory."""
    path = DATA_RAW_DIR / filename
    if isinstance(data, pd.DataFrame):
        data.to_csv(path, index=False)
        print(f"  Saved -> {path} ({len(data)} rows)")
    else:
        with open(path.with_suffix(".json"), "w") as f:
            json.dump(data, f, indent=2)
        path = path.with_suffix(".json")
        print(f"  Saved -> {path}")
    return path


def _normalize_name_col(df: pd.DataFrame, candidates: list[str] = None) -> pd.DataFrame:
    """Rename the first matching column to 'player_name'."""
    if candidates is None:
        candidates = ["Name", "PlayerName", "FullName", "GolferName"]
    for col in candidates:
        if col in df.columns and col != "player_name":
            df = df.rename(columns={col: "player_name"})
            break
    return df


# ── SportsData.io Client ──────────────────────────────────────────────────────

class SportsDataClient:
    """Wrapper for SportsData.io Golf API v2."""

    _MASTERS_KEYWORDS = ["masters", "augusta"]

    def __init__(self, api_key: str = SPORTSDATA_API_KEY):
        if not api_key:
            raise ValueError("SPORTSDATA_API_KEY not set. Add it to your .env file.")
        self.key = api_key
        self.base = f"{SPORTSDATA_BASE_URL}/json"

    def _url(self, path: str) -> str:
        return f"{self.base}/{path}"

    def _get(self, path: str, params: dict = None) -> dict | list:
        return _get(self._url(path), self.key, params)

    # ── Players ───────────────────────────────────────────────────────────────

    def get_players(self) -> pd.DataFrame:
        """All PGA Tour player biographical profiles."""
        print("[SportsData] Fetching all player profiles...")
        data = self._get("Players")
        df = pd.json_normalize(data)
        df = _normalize_name_col(df)
        _save(df, "sd_players.csv")
        return df

    # ── Tournament Schedule ───────────────────────────────────────────────────

    def get_tournaments(self, season: int) -> pd.DataFrame:
        """Full tournament schedule for a season."""
        print(f"[SportsData] Fetching {season} tournament schedule...")
        data = self._get(f"Tournaments/{season}")
        df = pd.json_normalize(data)
        _save(df, f"sd_tournaments_{season}.csv")
        return df

    def find_masters_id(self, season: int) -> Optional[int]:
        """
        Discover the Masters TournamentID from the season schedule.
        Searches tournament names for 'masters' or 'augusta' (case-insensitive).
        """
        df = self.get_tournaments(season)

        # Find name column
        name_col = next(
            (c for c in ["Name", "TournamentName", "EventName"] if c in df.columns),
            None
        )
        if name_col is None:
            print("  Warning: No tournament name column found in schedule.")
            return None

        mask = df[name_col].str.lower().str.contains(
            "|".join(self._MASTERS_KEYWORDS), na=False
        )
        matches = df[mask]
        if matches.empty:
            print(f"  Warning: Masters not found in {season} schedule.")
            return None

        id_col = next(
            (c for c in ["TournamentID", "TournamentId", "EventID", "ID"] if c in df.columns),
            None
        )
        if id_col is None:
            print("  Warning: No ID column found in tournament schedule.")
            return None

        tournament_id = int(matches.iloc[0][id_col])
        masters_name  = matches.iloc[0][name_col]
        print(f"  Found: '{masters_name}' -> TournamentID {tournament_id}")
        return tournament_id

    # ── Leaderboard ───────────────────────────────────────────────────────────

    def get_leaderboard(self, tournament_id: int, final: bool = False) -> pd.DataFrame:
        """
        Tournament leaderboard.
          final=False  -> Leaderboard/{id}       (live / pre-event field)
          final=True   -> LeaderboardFinal/{id}  (completed tournament)

        Response shape: {"TournamentID": ..., "Players": [...]} or a list.
        """
        endpoint = f"LeaderboardFinal/{tournament_id}" if final else f"Leaderboard/{tournament_id}"
        print(f"[SportsData] Fetching leaderboard for tournament {tournament_id} (final={final})...")
        data = self._get(endpoint)

        if isinstance(data, dict):
            players = data.get("Players", data.get("Leaderboard", []))
            if not players:
                # Flat dict — wrap in list
                players = [data]
        else:
            players = data

        df = pd.json_normalize(players)
        df = _normalize_name_col(df)
        return df

    def get_field(self, season: int = 2026) -> pd.DataFrame:
        """Current Masters field via the live leaderboard endpoint."""
        tournament_id = self.find_masters_id(season)
        if tournament_id is None:
            print("  Warning: Could not resolve Masters TournamentID. Returning empty DataFrame.")
            return pd.DataFrame(columns=["player_name"])

        df = self.get_leaderboard(tournament_id, final=False)
        _save(df, "sd_field.csv")
        return df

    # ── Projections ───────────────────────────────────────────────────────────

    def get_projections(self, season: int = 2026) -> pd.DataFrame:
        """
        PlayerTournamentProjectionStats for the upcoming Masters.
        This is the primary stat source for the model — it gives per-player
        projected scoring, driving, GIR, putts, and DFS points for this
        specific tournament, which is far more predictive than season averages.

        Falls back gracefully if projections are not yet published.
        """
        tournament_id = self.find_masters_id(season)
        if tournament_id is None:
            print("  Warning: Could not resolve Masters TournamentID for projections.")
            return pd.DataFrame()

        print(f"[SportsData] Fetching tournament projections for {tournament_id}...")
        try:
            data = self._get(f"PlayerTournamentProjectionStats/{tournament_id}")
        except Exception as e:
            print(f"  Warning: Projections not available yet -- {e}")
            return pd.DataFrame()

        if not data:
            print("  Warning: Projections endpoint returned empty response.")
            return pd.DataFrame()

        df = pd.json_normalize(data)
        df = _normalize_name_col(df)
        _save(df, "sd_projections.csv")
        return df

    # ── Rankings ──────────────────────────────────────────────────────────────

    def get_rankings(self, season: int = 2026) -> pd.DataFrame:
        """Official World Golf Rankings for a season."""
        print(f"[SportsData] Fetching {season} OWGR rankings...")
        data = self._get(f"Rankings/{season}")
        df = pd.json_normalize(data)
        df = _normalize_name_col(df)

        # Standardize rank column
        for col in df.columns:
            low = col.lower()
            if "rank" in low and col != "world_rank":
                df.rename(columns={col: "world_rank"}, inplace=True, errors="ignore")
                break

        _save(df, f"sd_rankings_{season}.csv")
        return df

    # ── Season Stats ──────────────────────────────────────────────────────────

    def get_player_season_stats(self, season: int = 2026) -> pd.DataFrame:
        """
        PGA Tour season statistics per player.

        Key columns used as SG proxies in features.py:
          DrivingDistance            -> sg_ott proxy
          GreensInRegulationPercentage -> sg_app proxy
          ScramblingPercentage       -> sg_atg proxy
          PuttingAverage             -> sg_putt proxy (inverted)
        """
        print(f"[SportsData] Fetching {season} player season stats...")
        data = self._get(f"PlayerSeasonStats/{season}")
        df = pd.json_normalize(data)
        df = _normalize_name_col(df)
        _save(df, f"sd_season_stats_{season}.csv")
        return df

    # ── Season Results (all completed tournaments) ────────────────────────────

    def get_season_results(self, season: int = 2026) -> pd.DataFrame:
        """
        Pull final leaderboards for every completed tournament in the season.
        Returns one row per player per tournament — used by features.py to
        compute recent form (recency-weighted finish percentile).

        Reuses the already-fetched tournament schedule to avoid an extra API call.
        Skips team/match-play events (Format != 'Stroke').
        """
        # Load from disk if already saved (avoids re-fetching schedule)
        sched_path = DATA_RAW_DIR / f"sd_tournaments_{season}.csv"
        if sched_path.exists():
            tournaments = pd.read_csv(sched_path)
        else:
            tournaments = self.get_tournaments(season)

        id_col   = next((c for c in ["TournamentID", "TournamentId", "ID"]
                         if c in tournaments.columns), None)
        name_col = next((c for c in ["Name", "TournamentName"] if c in tournaments.columns), None)
        date_col = next((c for c in ["EndDate", "StartDate"] if c in tournaments.columns), None)

        # Filter: completed stroke-play events only
        completed = tournaments[tournaments.get("IsOver", False) == True].copy()
        if "Format" in completed.columns:
            completed = completed[completed["Format"].str.lower() == "stroke"]

        print(f"[SportsData] Fetching season results: {len(completed)} completed events...")

        all_frames = []
        for _, row in completed.iterrows():
            tid  = int(row[id_col])
            name = row[name_col] if name_col else str(tid)
            date = row[date_col] if date_col else ""
            try:
                df = self.get_leaderboard(tid, final=True)
                df["TournamentID_event"] = tid
                df["tournament_name"]    = name
                df["event_end_date"]     = date
                all_frames.append(df)
                time.sleep(0.3)
            except Exception as e:
                print(f"  Warning: {name} ({tid}) -- {e}")

        if not all_frames:
            print("  Warning: No season results retrieved.")
            return pd.DataFrame()

        combined = pd.concat(all_frames, ignore_index=True)
        _save(combined, f"sd_season_results_{season}.csv")
        print(f"  Combined: {len(combined)} rows across {len(all_frames)} tournaments")
        return combined

    # ── Historical Masters ─────────────────────────────────────────────────────

    def get_historical_masters(self, years: list[int] = None) -> pd.DataFrame:
        """
        Masters leaderboard for each year in `years`, combined into one DataFrame.
        Discovers TournamentID dynamically per season from the schedule.
        """
        if years is None:
            years = list(range(2015, 2026))

        print(f"[SportsData] Fetching historical Masters results ({min(years)}-{max(years)})...")
        all_frames = []

        for year in years:
            try:
                tournament_id = self.find_masters_id(year)
                if tournament_id is None:
                    continue

                df = self.get_leaderboard(tournament_id, final=True)
                df["year"] = year
                all_frames.append(df)
                time.sleep(0.35)  # respect rate limits
            except Exception as e:
                print(f"  Warning: Could not fetch {year} Masters -- {e}")

        if not all_frames:
            print("  Warning: No historical data retrieved.")
            return pd.DataFrame()

        combined = pd.concat(all_frames, ignore_index=True)
        _save(combined, "sd_historical_masters.csv")
        return combined


# ── Master Collector ──────────────────────────────────────────────────────────

def collect_all_data(historical_years: list[int] = None, season: int = 2026) -> dict[str, pd.DataFrame]:
    """
    Run full data collection pipeline. Saves raw CSVs to data/raw/.
    Returns a dict of DataFrames ready for feature engineering in features.py.

    Keys returned:
      sd_field    -- current Masters field (from leaderboard)
      sd_rankings -- OWGR rankings
      sd_stats    -- season stats (used to compute SG proxies)
      sd_history  -- historical Masters leaderboards (2015-2025)
    """
    if historical_years is None:
        historical_years = list(range(2015, 2026))

    print("=" * 60)
    print("  Augusta 2026 -- Data Collection Pipeline (SportsData.io)")
    print("=" * 60)

    sd = SportsDataClient()
    datasets = {}

    datasets["sd_field"]          = sd.get_field(season)
    datasets["sd_rankings"]       = sd.get_rankings(season)
    datasets["sd_projections"]    = sd.get_projections(season)
    datasets["sd_stats"]          = sd.get_player_season_stats(season)
    datasets["sd_season_results"] = sd.get_season_results(season)   # 2026 completed events
    datasets["sd_history"]        = sd.get_historical_masters(historical_years)

    print("\n" + "=" * 60)
    print("  Data collection complete.")
    print("=" * 60)
    return datasets


if __name__ == "__main__":
    collect_all_data()
