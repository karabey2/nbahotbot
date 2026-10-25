"""Compare our ratings with external lists of great games (research/*.csv).

    python scripts/compare_benchmarks.py

For each listed game prints our tier (with thresholds proposed by calibrate.py) and the
game's percentile within its season. Past seasons only.
"""

from __future__ import annotations

import csv
import statistics
from collections import Counter, defaultdict
from pathlib import Path
from zoneinfo import ZoneInfo

from nbahot.data import cache
from nbahot.scoring.scorer import load_config

from calibrate import Row, load_rows, propose_thresholds, tier_of

ROOT = Path(__file__).resolve().parent.parent
ET = ZoneInfo("America/New_York")
TIER_LABELS = {5: "🚀", 4: "🔥🔥🔥", 3: "🔥🔥", 2: "🔥", 1: "💤"}


def main() -> None:
    seasons = sorted(int(p.name) for p in cache.CACHE_DIR.iterdir() if p.is_dir())
    config = load_config()
    rows = load_rows(seasons, config)
    thresholds = propose_thresholds(rows, len(seasons))

    by_season = defaultdict(list)
    for r in rows:
        by_season[r.season].append(r)
    percentile = {}
    for season_rows in by_season.values():
        ordered = sorted(season_rows, key=lambda r: r.rating.score)
        for i, r in enumerate(ordered):
            percentile[r.detail.game.id] = 100 * i / (len(ordered) - 1)

    print(f"{len(rows)} games, seasons {seasons}, thresholds {thresholds}\n")
    for title, items in (("WikiHoops top-10 (fan votes, regular season)", wikihoops(rows)),
                         ("Playoff games highlighted by media", playoffs(rows))):
        print(f"== {title}")
        for label, r in items:
            if r is None:
                print(f"  {'NOT FOUND':40}  {label}")
                continue
            d = r.detail
            tier = TIER_LABELS[tier_of(r.rating, thresholds)]
            print(f"  {tier:6} p{percentile[d.game.id]:5.1f}  {d.game.start_utc.astimezone(ET).date()} "
                  f"{d.game.away:>4} @ {d.game.home:<4}  {label}")
        found = [r for _, r in items if r]
        if found:
            tiers = Counter(tier_of(r.rating, thresholds) for r in found)
            print(f"  -> found {len(found)}/{len(items)}; tiers: "
                  + ", ".join(f"{TIER_LABELS[t]} {tiers[t]}" for t in range(5, 0, -1))
                  + f"; median percentile {statistics.median(percentile[r.detail.game.id] for r in found):.0f}")
        print()


def wikihoops(rows: list[Row]) -> list[tuple[str, Row | None]]:
    index = {(r.detail.game.start_utc.astimezone(ET).date().isoformat(), frozenset((r.detail.game.home, r.detail.game.away))): r
             for r in rows}
    result = []
    with open(ROOT / "research" / "wikihoops_top10.csv", encoding="utf-8") as f:
        for item in csv.DictReader(f):
            key = (item["date_et"], frozenset((item["team1"], item["team2"])))
            result.append((f"{item['season']} #{item['rank']}", index.get(key)))
    return result


def playoffs(rows: list[Row]) -> list[tuple[str, Row | None]]:
    result = []
    with open(ROOT / "research" / "playoff_highlights.csv", encoding="utf-8") as f:
        for item in csv.DictReader(f):
            teams = {item["team1"], item["team2"]}
            matches = [r for r in rows if r.season == int(item["season"]) and r.detail.season_type == 3
                       and {r.detail.game.home, r.detail.game.away} == teams
                       and item["note_contains"].lower() in r.detail.note.lower()]
            if len(matches) > 1:  # the source names a series, not a game: take the biggest comeback
                matches = [max(matches, key=lambda r: r.features.winner_max_deficit)]
            result.append((f"{item['season']} {item['source_summary']}", matches[0] if matches else None))
    return result


if __name__ == "__main__":
    main()
