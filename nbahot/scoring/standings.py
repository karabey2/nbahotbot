"""Standings before a game: how strong the two teams are and whether they are in a race.

Everything here is known before tip-off, so it cannot spoil the result.
Early in the season a few games say little, so a team's win percentage is pulled towards
last season's (PRIOR_GAMES virtual games at last season's rate).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass

from nbahot.data.base import GameDetail

EAST = {"ATL", "BOS", "BKN", "CHA", "CHI", "CLE", "DET", "IND", "MIA", "MIL", "NY", "ORL", "PHI", "TOR", "WSH"}
WEST = {"DAL", "DEN", "GS", "HOU", "LAC", "LAL", "MEM", "MIN", "NO", "OKC", "PHX", "POR", "SAC", "SA", "UTAH"}
PRIOR_GAMES = 10
LATE_SEASON_GAMES = 65  # both teams have played this many: the last ~17 games of an 82-game season
# Places in a conference where a race matters: the top seed, the 6/7 line (playoffs vs play-in),
# the 10/11 line (play-in vs vacation). Two teams in the same zone are racing each other.
RACE_ZONES = ((1, 3), (5, 8), (9, 12))


def conference(team: str) -> str:
    return "E" if team in EAST else "W"


@dataclass(frozen=True)
class Record:
    wins: int = 0
    losses: int = 0

    @property
    def games(self) -> int:
        return self.wins + self.losses

    def pct(self, prior: float = 0.5) -> float:
        return (self.wins + prior * PRIOR_GAMES) / (self.games + PRIOR_GAMES)

    def add(self, won: bool) -> Record:
        return Record(self.wins + won, self.losses + (not won))

    def remove(self, won: bool) -> Record:
        return Record(max(self.wins - won, 0), max(self.losses - (not won), 0))


@dataclass(frozen=True)
class MatchupContext:
    home_pct: float
    away_pct: float
    home_rank: int  # place in own conference, 1 = best
    away_rank: int
    min_games: int

    @property
    def weaker_pct(self) -> float:
        return min(self.home_pct, self.away_pct)


def ranks(table: dict[str, Record], priors: dict[str, float]) -> dict[str, int]:
    result = {}
    for teams in (EAST, WEST):
        ordered = sorted(teams, key=lambda t: table.get(t, Record()).pct(priors.get(t, 0.5)), reverse=True)
        result.update({team: place for place, team in enumerate(ordered, 1)})
    return result


def context_for(home: str, away: str, table: dict[str, Record], priors: dict[str, float]) -> MatchupContext:
    place = ranks(table, priors)
    h, a = table.get(home, Record()), table.get(away, Record())
    return MatchupContext(h.pct(priors.get(home, 0.5)), a.pct(priors.get(away, 0.5)),
                          place.get(home, 15), place.get(away, 15), min(h.games, a.games))


def is_race(ctx: MatchupContext, home: str, away: str) -> bool:
    if ctx.min_games < LATE_SEASON_GAMES or conference(home) != conference(away):
        return False
    return any(lo <= ctx.home_rank <= hi and lo <= ctx.away_rank <= hi for lo, hi in RACE_ZONES)


def home_won(detail: GameDetail) -> bool:
    last = detail.plays[-1]
    return last.home_score > last.away_score


def history_contexts(details: list[GameDetail], priors: dict[str, float]) -> dict[str, MatchupContext]:
    """Context of every game of a cached season, from the standings right before it."""
    table: dict[str, Record] = defaultdict(Record)
    contexts = {}
    for detail in sorted(details, key=lambda d: d.game.start_utc):
        g = detail.game
        contexts[g.id] = context_for(g.home, g.away, table, priors)
        if detail.season_type == 2 and detail.plays:
            won = home_won(detail)
            table[g.home] = table[g.home].add(won)
            table[g.away] = table[g.away].add(not won)
    return contexts


def final_pcts(details: list[GameDetail]) -> dict[str, float]:
    """Regular-season win percentage of every team: the prior for the next season."""
    table: dict[str, Record] = defaultdict(Record)
    for detail in details:
        if detail.season_type == 2 and detail.plays:
            won = home_won(detail)
            table[detail.game.home] = table[detail.game.home].add(won)
            table[detail.game.away] = table[detail.game.away].add(not won)
    return {team: round(rec.wins / rec.games, 3) for team, rec in sorted(table.items()) if rec.games}


def table_before_night(current: dict[str, Record], night: list[GameDetail]) -> dict[str, Record]:
    """Live standings already include last night's games: take their results back out."""
    table = dict(current)
    for detail in night:
        if detail.season_type == 2 and detail.game.is_final and detail.plays:
            won = home_won(detail)
            g = detail.game
            table[g.home] = table.get(g.home, Record()).remove(won)
            table[g.away] = table.get(g.away, Record()).remove(not won)
    return table
