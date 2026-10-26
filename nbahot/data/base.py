"""Source-independent game data models and the provider interface."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Protocol

REGULATION_PERIODS = 4
QUARTER_SECONDS = 12 * 60
OVERTIME_SECONDS = 5 * 60


@dataclass(frozen=True)
class Game:
    id: str
    start_utc: datetime
    home: str  # team abbreviation, e.g. "MIN"
    away: str
    is_final: bool
    status: str = ""  # source status, e.g. "STATUS_POSTPONED"

    @property
    def is_postponed(self) -> bool:
        return any(word in self.status for word in ("POSTPONED", "CANCELED", "CANCELLED", "SUSPENDED"))


@dataclass(frozen=True)
class Play:
    period: int
    clock_seconds: float  # time remaining in the period
    home_score: int
    away_score: int
    is_scoring: bool
    team: str | None  # abbreviation of the team credited with the play
    text: str
    wallclock: datetime | None
    home_win_prob: float | None = None  # 0..1, None if the source has no win probability
    points_attempted: int = 0  # shots only: 2 or 3 for a field goal, 1 for a free throw

    @property
    def is_shot(self) -> bool:
        return self.points_attempted > 0

    @property
    def elapsed_seconds(self) -> float:
        """Game time elapsed since tip-off at the moment of this play."""
        if self.period <= REGULATION_PERIODS:
            before = (self.period - 1) * QUARTER_SECONDS
            length = QUARTER_SECONDS
        else:
            before = REGULATION_PERIODS * QUARTER_SECONDS + (self.period - REGULATION_PERIODS - 1) * OVERTIME_SECONDS
            length = OVERTIME_SECONDS
        return before + (length - self.clock_seconds)


@dataclass(frozen=True)
class PlayerLine:
    id: str
    name: str
    team: str
    played: bool
    minutes: int = 0
    points: int = 0
    rebounds: int = 0
    assists: int = 0
    steals: int = 0
    blocks: int = 0


@dataclass(frozen=True)
class GameDetail:
    game: Game
    plays: list[Play]
    players: list[PlayerLine] = field(default_factory=list)
    end_utc: datetime | None = None  # wallclock of the final play
    season_type: int = 2  # 1 preseason, 2 regular, 3 playoffs, 5 play-in
    note: str = ""  # e.g. "NBA Finals - Game 7"; known before tip-off, so not a spoiler

    @property
    def periods(self) -> int:
        return max((p.period for p in self.plays), default=0)


class GameDataProvider(Protocol):
    def list_games(self, game_date: date) -> list[Game]:
        """Games scheduled on the given US (Eastern) calendar date."""
        ...

    def get_game_detail(self, game_id: str) -> GameDetail:
        ...
