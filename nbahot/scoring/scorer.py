"""Turns game features into an excitement score (0..100) and a tier (1..5)."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from nbahot.scoring.features import Features

DEFAULT_CONFIG = Path(__file__).resolve().parents[2] / "config" / "scoring.yaml"
PLAYOFFS, PLAY_IN = 3, 5


@dataclass(frozen=True)
class Rating:
    score: float
    tier: int
    game_score: float  # weighted features only, without bonuses
    cosmic_reasons: tuple[str, ...]
    soft_bonus: float = 0.0  # part of `score` from big names and standings; never counts towards tier 5

    @property
    def cosmic_score(self) -> float:
        return self.score - self.soft_bonus


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def normalize(value: float, lo: float, hi: float, scale: str = "linear") -> float:
    if scale == "log":
        value, lo, hi = (math.log(max(v, 1e-6)) for v in (value, lo, hi))
    if hi == lo:
        return 0.0
    return min(max((value - lo) / (hi - lo), 0.0), 1.0)


def game_score(features: Features, config: dict[str, Any]) -> float:
    total = weights = 0.0
    for name, spec in config["features"].items():
        value = getattr(features, name)
        if value is None:
            continue
        total += spec["weight"] * normalize(value, spec["lo"], spec["hi"], spec.get("scale", "linear"))
        weights += spec["weight"]
    return 100 * total / weights if weights else 0.0


def individual_bonus(features: Features, config: dict[str, Any]) -> float:
    spec = config["bonuses"]
    star = spec["star_points"]
    points = star["max"] * normalize(features.star_points, star["lo"], star["hi"])
    return points + spec["triple_double"] * min(features.triple_doubles, 2)


def stage_bonus(features: Features, config: dict[str, Any]) -> float:
    spec = config["bonuses"]
    if features.season_type == PLAYOFFS:
        points = spec["playoffs"] + (spec.get(features.stage, 0) if features.stage else 0)
        return points + (spec["game7"] if features.game_number == 7 else 0)
    return spec["play_in"] if features.season_type == PLAY_IN else 0.0


def bonus(features: Features, config: dict[str, Any]) -> float:
    return individual_bonus(features, config) + stage_bonus(features, config)


def star_bonus(features: Features, config: dict[str, Any]) -> float:
    spec = config.get("stars")
    if not spec:
        return 0.0
    points = min(spec["presence"] * features.stars_played, spec["presence_max"])
    big = spec["big_game"]
    points += big["max"] * normalize(features.best_star_points, big["lo"], big["hi"])
    points += spec["triple_double"] * min(features.star_triple_doubles, 1)
    return min(points, spec["max"])


def matchup_bonus(features: Features, config: dict[str, Any]) -> float:
    """Regular season only: strong opponents, or a late-season race between them."""
    spec = config.get("matchup")
    if not spec or features.season_type != 2 or features.matchup_weaker_pct is None:
        return 0.0
    quality = spec["quality"]
    points = quality["max"] * normalize(features.matchup_weaker_pct, quality["lo"], quality["hi"])
    points += spec["race"] if features.race else 0
    return min(points, spec["max"])


# Groups of weighted features for explaining a score (the rest are bonuses).
FEATURE_GROUPS = {
    "концовка": ("clutch_close_share", "clutch_swings", "decisive_seconds", "overtimes", "final_margin"),
    "ход игры": ("swings", "winner_max_deficit", "wp_movement", "wp_clutch_uncertainty", "winner_min_wp"),
    "качество игры": ("true_shooting", "free_throw_rate"),
}


def explain(features: Features, config: dict[str, Any]) -> dict[str, float]:
    """Points by source, in score units; they add up to the uncapped score."""
    specs = {n: s for n, s in config["features"].items() if getattr(features, n) is not None}
    weights = sum(s["weight"] for s in specs.values()) or 1.0
    parts = {}
    for group, names in FEATURE_GROUPS.items():
        parts[group] = sum(100 * specs[n]["weight"] * normalize(getattr(features, n), specs[n]["lo"], specs[n]["hi"],
                                                                specs[n].get("scale", "linear")) / weights
                           for n in names if n in specs)
    parts["личные"] = individual_bonus(features, config)
    parts["стадия"] = stage_bonus(features, config)
    parts["звёзды"] = star_bonus(features, config)
    parts["таблица"] = matchup_bonus(features, config)
    return parts


def cosmic_reasons(features: Features, config: dict[str, Any]) -> tuple[str, ...]:
    reasons = []
    for name, rule in config["cosmic"].items():
        if all(_check(features, key, limit) for key, limit in rule.items()):
            reasons.append(name)
    return tuple(reasons)


def _check(features: Features, key: str, limit: float) -> bool:
    field, bound = key.rsplit("_", 1)
    value = getattr(features, field)
    if value is None:
        return False
    return value <= limit if bound == "max" else value >= limit


def tier_for(score: float, thresholds: list[float]) -> int:
    return 1 + sum(score >= t for t in thresholds)


def final_tier(rating: Rating, thresholds: list[float]) -> int:
    """Tier 5 needs an exceptional event and enough points without the star bonus."""
    tier = tier_for(rating.score, thresholds)
    if tier == 5 and (not rating.cosmic_reasons or tier_for(rating.cosmic_score, thresholds) < 5):
        return 4
    return tier


def rate(features: Features, config: dict[str, Any]) -> Rating:
    base = game_score(features, config)
    without_stars = min(base + bonus(features, config), 100.0)  # what tier 5 is judged on
    score = min(without_stars + star_bonus(features, config) + matchup_bonus(features, config), 100.0)
    rating = Rating(score, 0, base, cosmic_reasons(features, config), score - without_stars)
    return Rating(score, final_tier(rating, config["tiers"]), base, rating.cosmic_reasons, rating.soft_bonus)
