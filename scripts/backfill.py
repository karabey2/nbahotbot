"""Download whole past seasons from ESPN into the compact cache (cache/espn/<season>/).

    python scripts/backfill.py 2022 2023 2024 2025 2026   # season = year it ends (2025-26 -> 2026)

Resumable: games already in the cache are skipped (--refresh re-downloads them, e.g. after the cache format grows). Preseason and All-Star games are ignored.
"""

from __future__ import annotations

import argparse
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta

from nbahot.data import cache
from nbahot.data.espn import EspnProvider, parse_summary

NBA_TEAMS = {
    "ATL", "BKN", "BOS", "CHA", "CHI", "CLE", "DAL", "DEN", "DET", "GS", "HOU", "IND", "LAC", "LAL", "MEM",
    "MIA", "MIL", "MIN", "NO", "NY", "OKC", "ORL", "PHI", "PHX", "POR", "SA", "SAC", "TOR", "UTAH", "WSH",
}
KEEP_SEASON_TYPES = {2, 3, 5}  # regular season, playoffs, play-in


def season_game_ids(provider: EspnProvider, season: int, workers: int) -> list[str]:
    days = [date(season - 1, 10, 1) + timedelta(days=i) for i in range((date(season, 6, 30) - date(season - 1, 10, 1)).days + 1)]
    ids: list[str] = []
    with ThreadPoolExecutor(workers) as pool:
        for raw in pool.map(provider.fetch_scoreboard_raw, days):
            for event in raw.get("events", []):
                # placeholders (e.g. undecided NBA Cup slots) have no abbreviation and are filtered out
                teams = {c["team"].get("abbreviation", "") for c in event["competitions"][0]["competitors"]}
                completed = event["competitions"][0]["status"]["type"]["completed"]
                if event["season"]["type"] in KEEP_SEASON_TYPES and teams <= NBA_TEAMS and completed:
                    ids.append(event["id"])
    return ids


def fetch_one(provider: EspnProvider, season: int, game_id: str) -> str:
    detail = parse_summary(provider.fetch_summary_raw(game_id))
    if not detail.plays:
        return "no-plays"
    cache.save(detail, cache.path_for(season, game_id))
    return "ok"


def backfill(season: int, workers: int, refresh: bool = False) -> None:
    provider = EspnProvider()
    ids = season_game_ids(provider, season, workers)
    todo = ids if refresh else [i for i in ids if not cache.path_for(season, i).exists()]
    print(f"season {season}: {len(ids)} games, {len(ids) - len(todo)} cached, fetching {len(todo)}", flush=True)

    stats = {"ok": 0, "no-plays": 0, "error": 0}
    with ThreadPoolExecutor(workers) as pool:
        futures = {pool.submit(fetch_one, provider, season, i): i for i in todo}
        for n, future in enumerate(as_completed(futures), 1):
            try:
                stats[future.result()] += 1
            except Exception as exc:  # keep going, a rerun retries failed games
                stats["error"] += 1
                print(f"  {futures[future]}: {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
            if n % 200 == 0:
                print(f"  {n}/{len(todo)} {stats}", flush=True)
    print(f"season {season} done: {stats}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seasons", nargs="+", type=int)
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--refresh", action="store_true", help="re-download games that are already cached")
    args = parser.parse_args()
    for season in args.seasons:
        backfill(season, args.workers, args.refresh)


if __name__ == "__main__":
    main()
