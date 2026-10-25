"""Raw excitement features of a finished game.

Features are internal only: many of them (margin, overtimes) are spoilers by themselves
and must never reach the user directly, only through the aggregated tier.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nbahot.data.base import QUARTER_SECONDS, REGULATION_PERIODS, GameDetail, PlayerLine
from nbahot.scoring.standings import MatchupContext, is_race

CLUTCH_START = REGULATION_PERIODS * QUARTER_SECONDS - 5 * 60  # last 5 minutes of regulation
CLOSE_MARGIN = 5


@dataclass(frozen=True)
class Features:
    final_margin: int
    overtimes: int
    clutch_close_share: float  # share of clutch time (incl. OT) with margin <= CLOSE_MARGIN
    clutch_swings: int  # lead changes + ties during clutch time
    decisive_seconds: float  # game time between the winner taking the lead for good and the end
    swings: int  # lead changes + ties during the whole game
    winner_max_deficit: int
    wp_movement: float | None  # sum of |delta win probability|
    wp_clutch_uncertainty: float | None  # mean of 1 - |2p - 1| over clutch time, 1 = coin flip
    winner_min_wp: float | None  # lowest win probability of the eventual winner
    star_points: int
    triple_doubles: int
    season_type: int
    stage: str  # "finals", "conf_finals" or "" (from the pre-game note, not a spoiler)
    game_number: int  # game of a playoff series, 0 if unknown
    stars_played: int = 0  # big names who stepped on the floor
    best_star_points: int = 0
    star_triple_doubles: int = 0
    matchup_weaker_pct: float | None = None  # win % of the weaker team before the game
    race: bool = False  # late season, both teams fighting for the same places


def clean_scores(values: list[int]) -> list[int]:
    """Apply score corrections retroactively: points that were later rescinded never count.

    ESPN sometimes lowers an already credited score. A running suffix minimum makes the
    series monotonic and consistent with the final score, so a rescinded basket cannot
    create a fake lead change.
    """
    cleaned = list(values)
    for i in range(len(cleaned) - 2, -1, -1):
        cleaned[i] = min(cleaned[i], cleaned[i + 1])
    return cleaned


def compute_features(detail: GameDetail, stars: set[str] = frozenset(),
                     context: MatchupContext | None = None) -> Features:
    plays = detail.plays
    if not plays:
        raise ValueError(f"game {detail.game.id} has no play-by-play")

    home = clean_scores([p.home_score for p in plays])
    away = clean_scores([p.away_score for p in plays])
    margins = [h - a for h, a in zip(home, away)]
    times = [p.elapsed_seconds for p in plays]
    end = times[-1]
    final = margins[-1]
    winner_sign = 1 if final > 0 else -1

    swings = clutch_swings = 0
    leader = 0  # sign of the last non-zero margin
    state = 0  # sign of the current margin, 0 while tied
    decisive_time = 0.0  # moment the winner last went ahead (from behind or from a tie)
    for i, m in enumerate(margins):
        sign = (m > 0) - (m < 0)
        if (sign != 0 and leader != 0 and sign != leader) or (sign == 0 and state != 0):
            swings += 1
            if times[i] >= CLUTCH_START:
                clutch_swings += 1
        if sign != state and sign == winner_sign:
            decisive_time = times[i]
        state = sign
        if sign != 0:
            leader = sign

    close_time = clutch_time = 0.0
    wp_uncertainty_area = 0.0
    for i in range(len(plays) - 1):
        start, stop = max(times[i], CLUTCH_START), times[i + 1]
        if stop <= start:
            continue
        span = stop - start
        clutch_time += span
        if abs(margins[i]) <= CLOSE_MARGIN:
            close_time += span
        wp = plays[i].home_win_prob
        if wp is not None:
            wp_uncertainty_area += span * (1 - abs(2 * wp - 1))

    wps = [p.home_win_prob for p in plays if p.home_win_prob is not None]
    has_wp = len(wps) >= len(plays) * 0.9
    winner_wps = [wp if winner_sign > 0 else 1 - wp for wp in wps]
    star_lines = [p for p in detail.players if p.played and p.id in stars]

    return Features(
        final_margin=abs(final),
        overtimes=max(detail.periods - REGULATION_PERIODS, 0),
        clutch_close_share=close_time / clutch_time if clutch_time else 0.0,
        clutch_swings=clutch_swings,
        decisive_seconds=end - decisive_time,
        swings=swings,
        winner_max_deficit=max(0, max(-m * winner_sign for m in margins)),
        wp_movement=sum(abs(b - a) for a, b in zip(wps, wps[1:])) if has_wp else None,
        wp_clutch_uncertainty=wp_uncertainty_area / clutch_time if has_wp and clutch_time else None,
        winner_min_wp=min(winner_wps) if has_wp else None,
        star_points=max((p.points for p in detail.players), default=0),
        triple_doubles=sum(_is_triple_double(p) for p in detail.players),
        season_type=detail.season_type,
        stage=_stage(detail.note),
        game_number=int(m.group(1)) if (m := re.search(r"game (\d)", detail.note.lower())) else 0,
        stars_played=len(star_lines),
        best_star_points=max((p.points for p in star_lines), default=0),
        star_triple_doubles=sum(_is_triple_double(p) for p in star_lines),
        matchup_weaker_pct=context.weaker_pct if context else None,
        race=bool(context and is_race(context, detail.game.home, detail.game.away)),
    )


def _stage(note: str) -> str:
    note = note.lower()
    if "nba finals" in note:
        return "finals"
    if re.search(r"(east|west|conf\.?|conference) finals", note):
        return "conf_finals"
    return ""


def _is_triple_double(player: PlayerLine) -> bool:
    stats = (player.points, player.rebounds, player.assists, player.steals, player.blocks)
    return sum(s >= 10 for s in stats) >= 3
