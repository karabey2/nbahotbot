"""Per-user bonus for favorite teams and players.

The bonus depends only on who is in the game (team) or who stepped on the floor (player),
never on the result or on player stats, so it cannot leak how the game went.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from nbahot.data.base import GameDetail
from nbahot.scoring.scorer import Rating, tier_for

COSMIC = 5


@dataclass(frozen=True)
class PersonalRating:
    tier: int
    score: float
    favorite_teams: tuple[str, ...]
    favorite_players: tuple[str, ...]  # favorites who played
    missing_players: tuple[str, ...]  # favorites on one of the rosters who did not play

    @property
    def is_favorite(self) -> bool:
        return bool(self.favorite_teams or self.favorite_players or self.missing_players)


def personalize(rating: Rating, detail: GameDetail, favorites: dict[str, Any], thresholds: list[float]) -> PersonalRating:
    teams = tuple(t for t in favorites.get("teams") or [] if t in (detail.game.home, detail.game.away))

    by_id = {p.id: p for p in detail.players}
    played, missing = [], []
    for fav in favorites.get("players") or []:
        line = by_id.get(str(fav.get("espn_id")))
        if line is not None:
            # "ru" is the name in the genitive for the digest ("без Леброна"), optional
            (played if line.played else missing).append(fav["name"] if line.played else fav.get("ru") or fav["name"])

    spec = favorites.get("bonus") or {}
    extra = spec.get("team", 0) * len(teams) + spec.get("player", 0) * len(played)
    extra = min(extra, spec.get("max_total", extra))
    score = min(rating.score + extra, 100.0)

    # A bonus can lift a game up to tier 4 but never makes it cosmic.
    tier = rating.tier if rating.tier == COSMIC else max(rating.tier, min(tier_for(score, thresholds), COSMIC - 1))
    return PersonalRating(tier, score, teams, tuple(played), tuple(missing))
