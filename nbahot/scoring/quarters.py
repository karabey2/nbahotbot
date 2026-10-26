"""Which quarter to start watching from.

Every regulation quarter gets a liveliness from 0 to 1: shooting efficiency (weighted most:
good shooting matters more than lots of shots), how close the score was, lead changes and
back-and-forth of the win probability (a team pulling away does not count), and fewer
free throws (a game that keeps stopping for fouls is tiring to watch). Each part is compared with the same quarter of other games
(10th..90th percentile from past seasons, config/quarter_bounds.yaml), since a first quarter
is naturally closer and calmer than a fourth.

If the first quarter(s) are dull and the rest is lively, the digest suggests starting later
("с 3-й четверти"); if the game just gets clearly better, it says so ("вторая половина
интереснее") so that a slow start does not make you switch off. That hints at how the game
develops, but says nothing about the result. The opposite (a better first half) is never said:
it would hint at a blowout.
"""

from __future__ import annotations

import statistics
from pathlib import Path
from typing import Any

import yaml

from nbahot.scoring.features import Features, QuarterStats

BOUNDS_FILE = Path(__file__).resolve().parents[2] / "config" / "quarter_bounds.yaml"
COMPONENTS = ("true_shooting", "close_share", "swings", "wp_swing", "free_throws")
LOWER_IS_BETTER = {"free_throws"}  # a quarter full of free throws keeps stopping


def load_bounds(path: Path = BOUNDS_FILE) -> dict[int, dict[str, list[float]]]:
    if not path.exists():
        return {}
    return {int(q): parts for q, parts in (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).items()}


def compute_bounds(all_features: list[Features]) -> dict[int, dict[str, list[float]]]:
    bounds: dict[int, dict[str, list[float]]] = {}
    for number in range(1, 5):
        bounds[number] = {}
        for name in COMPONENTS:
            values = sorted(v for f in all_features if len(f.quarters) == 4
                            and (v := getattr(f.quarters[number - 1], name)) is not None)
            if values:
                bounds[number][name] = [round(values[len(values) // 10], 4), round(values[len(values) * 9 // 10], 4)]
    return bounds


def liveliness(stats: QuarterStats, number: int, bounds: dict, weights: dict[str, float]) -> float:
    total = weight_sum = 0.0
    for name, weight in weights.items():
        value, limits = getattr(stats, name), bounds.get(number, {}).get(name)
        if value is None or not limits or limits[1] <= limits[0]:
            continue
        share = min(max((value - limits[0]) / (limits[1] - limits[0]), 0.0), 1.0)
        total += weight * (1 - share if name in LOWER_IS_BETTER else share)
        weight_sum += weight
    return total / weight_sum if weight_sum else 0.5


def quarter_liveliness(features: Features, bounds: dict, spec: dict[str, Any]) -> list[float]:
    return [liveliness(q, n, bounds, spec["weights"]) for n, q in enumerate(features.quarters, 1)]


def start_quarter(features: Features, bounds: dict, spec: dict[str, Any]) -> int:
    """1 means "watch from the start"; 2-4 skips dull opening quarters before a lively rest."""
    if len(features.quarters) != 4 or not bounds:
        return 1
    lively = quarter_liveliness(features, bounds, spec)
    start = 1
    while start <= 3 and lively[start - 1] < spec["dull_below"]:
        start += 1
    if start > 1 and statistics.mean(lively[start - 1:]) >= spec["rest_at_least"]:
        return start
    return 1


def watch_hint(features: Features, bounds: dict, spec: dict[str, Any]) -> str | None:
    """Strong hint (skip dull quarters) or soft hint (it gets better), or None."""
    start = start_quarter(features, bounds, spec)
    if start > 1:
        return f"с {start}-й четверти"
    if len(features.quarters) != 4 or not bounds:
        return None
    lively = quarter_liveliness(features, bounds, spec)
    gain, rest_at_least = spec["soft_gain"], spec["rest_at_least"]
    second_half = statistics.mean(lively[2:])
    if second_half - statistics.mean(lively[:2]) >= gain and second_half >= rest_at_least:
        return "⤴ вторая половина интереснее"
    if statistics.mean(lively[1:]) - lively[0] >= gain + 0.05 and statistics.mean(lively[1:]) >= rest_at_least:
        return "⤴ дальше интереснее"
    return None
