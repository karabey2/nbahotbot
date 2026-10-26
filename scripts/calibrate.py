"""Calibrate tier thresholds on cached past seasons.

    python scripts/calibrate.py                 # all cached seasons, report only
    python scripts/calibrate.py 2024 2025 --write

Tiers 2..4 are set by percentiles of the score distribution, the cosmic threshold so that
about COSMIC_PER_SEASON (2) games per season that also pass a `cosmic` rule reach tier 5.
Prints only past-season games.
"""

from __future__ import annotations

import argparse
import re
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass
from zoneinfo import ZoneInfo

import yaml

from nbahot.data import cache
from nbahot.data.base import GameDetail
from nbahot.scoring.features import Features, compute_features
from nbahot.scoring.scorer import DEFAULT_CONFIG, Rating, final_tier, load_config, rate
from nbahot.scoring.quarters import BOUNDS_FILE, compute_bounds, start_quarter
from nbahot.scoring.standings import final_pcts, history_contexts
from nbahot.scoring.stars import build_star_list

# Share of games below tiers 2, 3, 4 (cumulative): 38% 💤, 35% 🔥, 20% 🔥🔥, ~7% 🔥🔥🔥
TIER_PERCENTILES = (0.38, 0.73, 0.93)
COSMIC_PER_SEASON = 2.25  # with 4 seasons: 9 games; keeps the 2026 Finals G4 (29-point comeback)
ET = ZoneInfo("America/New_York")


@dataclass
class Row:
    season: int
    detail: GameDetail
    features: Features
    rating: Rating


def quantile(sorted_values: list[float], q: float) -> float:
    return sorted_values[min(int(q * len(sorted_values)), len(sorted_values) - 1)]


def propose_thresholds(rows: list[Row], seasons: int) -> list[float]:
    scores = sorted(r.rating.score for r in rows)
    t2, t3, t4 = (round(quantile(scores, q), 1) for q in TIER_PERCENTILES)
    eligible = sorted((r.rating.cosmic_score for r in rows if r.rating.cosmic_reasons), reverse=True)
    k = max(round(COSMIC_PER_SEASON * seasons), 1)
    t5 = eligible[k - 1] if len(eligible) >= k else (eligible[-1] if eligible else 100.0)
    return [t2, t3, t4, round(max(t5, t4 + 1), 1)]


def tier_of(rating: Rating, thresholds: list[float]) -> int:
    return final_tier(rating, thresholds)


def load_rows(seasons: list[int], config: dict) -> list[Row]:
    """Rate every cached game. Stars and win-% priors come from the previous season, like in production."""
    details = {s: cache.load_season(s) for s in seasons}
    rows = []
    for season in seasons:
        previous = details.get(season - 1)
        if previous is None:
            path = cache.CACHE_DIR / str(season - 1)
            previous = cache.load_season(season - 1) if path.exists() else details[season]
        stars = {str(s["espn_id"]) for s in build_star_list(previous)}
        priors = final_pcts(previous) if previous is not details[season] else {}
        contexts = history_contexts(details[season], priors)
        for detail in details[season]:
            features = compute_features(detail, stars, contexts.get(detail.game.id))
            rows.append(Row(season, detail, features, rate(features, config)))
    return rows


def describe(row: Row) -> str:
    d = row.detail
    note = f"  [{d.note}]" if d.note else ""
    return f"{d.game.start_utc.astimezone(ET).date()}  {d.game.away:>4} @ {d.game.home:<4} score {row.rating.score:5.1f}  {','.join(row.rating.cosmic_reasons)}{note}"


def write_thresholds(thresholds: list[float]) -> None:
    text = DEFAULT_CONFIG.read_text(encoding="utf-8")
    text = re.sub(r"^tiers: \[.*\]$", f"tiers: {thresholds}", text, count=1, flags=re.MULTILINE)
    DEFAULT_CONFIG.write_text(text, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("seasons", nargs="*", type=int, help="default: every cached season")
    parser.add_argument("--write", action="store_true", help="store proposed thresholds in config/scoring.yaml")
    parser.add_argument("--top", type=int, default=10, help="non-cosmic top games to list")
    args = parser.parse_args()

    seasons = args.seasons or sorted(int(p.name) for p in cache.CACHE_DIR.iterdir() if p.is_dir())
    config = load_config()
    rows = load_rows(seasons, config)
    print(f"{len(rows)} games in seasons {seasons}\n")

    proposed = propose_thresholds(rows, len(seasons))
    for label, thresholds in (("current", config["tiers"]), ("proposed", proposed)):
        print(f"{label} thresholds {thresholds}")
        for season in seasons:
            counts = Counter(tier_of(r.rating, thresholds) for r in rows if r.season == season)
            total = sum(counts.values())
            shares = "  ".join(f"T{t}: {counts[t]:4} ({counts[t] / total:4.0%})" for t in range(1, 6))
            print(f"  {season}: {shares}")
        print()

    by_season = defaultdict(list)
    for r in rows:
        if tier_of(r.rating, proposed) == 5:
            by_season[r.season].append(r)
    print("🚀 with proposed thresholds:")
    for season in seasons:
        print(f"  {season}: {len(by_season[season])}")
        for r in sorted(by_season[season], key=lambda r: -r.rating.score):
            print(f"    {describe(r)}")

    eligible = Counter(r.season for r in rows if r.rating.cosmic_reasons)
    reasons = Counter(reason for r in rows for reason in r.rating.cosmic_reasons)
    print(f"\ncosmic-eligible games per season: {dict(eligible)}; by rule: {dict(reasons)}")

    print(f"\ntop {args.top} without 🚀:")
    for r in sorted((r for r in rows if tier_of(r.rating, proposed) < 5), key=lambda r: -r.rating.score)[: args.top]:
        print(f"  {r.season}  {describe(r)}")

    print("\nfeature distribution (p10 / median / p90), check that normalization anchors are not saturated:")
    for name in config["features"]:
        values = sorted(v for r in rows if (v := getattr(r.features, name)) is not None)
        print(f"  {name:22} {quantile(values, 0.1):8.3f} {statistics.median(values):8.3f} {quantile(values, 0.9):8.3f}")

    values = sorted(r.features.true_shooting for r in rows if r.features.true_shooting is not None)
    if values:
        print(f"\ntrue shooting (both teams): p10 {quantile(values, .1):.3f}  median {statistics.median(values):.3f}"
              f"  p90 {quantile(values, .9):.3f}  ({len(values)} games with shot data)")

    bounds = compute_bounds([r.features for r in rows if r.detail.season_type == 2])
    spec = config.get("quarters")
    if spec and bounds:
        hints, total = Counter(), Counter()
        for r in rows:
            tier = tier_of(r.rating, proposed)
            if tier >= 2:
                total[tier] += 1
                start = start_quarter(r.features, bounds, spec)
                if start > 1:
                    hints[tier, start] += 1
        print("\n'с N-й четверти' hints by tier: "
              + "  ".join(f"T{t}: {sum(v for (tt, _), v in hints.items() if tt == t)}/{total[t]}" for t in sorted(total))
              + "  by quarter: " + str(dict(sorted(Counter(s for (_, s) in hints.elements()).items()))))

    if args.write:
        write_thresholds(proposed)
        print(f"\nwrote tiers: {proposed} to {DEFAULT_CONFIG}")
        if bounds:
            BOUNDS_FILE.write_text("# Per-quarter 10th/90th percentiles of each liveliness part, regular season.\n"
                                   "# Generated by scripts/calibrate.py --write.\n"
                                   + yaml.safe_dump(bounds, sort_keys=False), encoding="utf-8")
            print(f"wrote quarter bounds to {BOUNDS_FILE}")


if __name__ == "__main__":
    main()
