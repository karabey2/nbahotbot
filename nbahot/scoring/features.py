"""Raw excitement features of a finished game.

Features are internal only: many of them (margin, overtimes) are spoilers by themselves
and must never reach the user directly, only through the aggregated tier.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from nbahot.data.base import QUARTER_SECONDS, REGULATION_PERIODS, GameDetail, Play, PlayerLine
from nbahot.scoring.standings import MatchupContext, is_race

CLUTCH_START = REGULATION_PERIODS * QUARTER_SECONDS - 5 * 60  # last 5 minutes of regulation
CLOSE_MARGIN = 5
QUARTER_CLOSE_MARGIN = 6
MIN_FIELD_GOALS = 10  # fewer shots than this (e.g. old cache without shot data): efficiency unknown
# A whole game has ~170 field goal attempts and a true shooting of ~0.58. ESPN's 2021-22 play-by-play
# marks shots differently (efficiency comes out at ~0.13), so implausible games get no efficiency.
MIN_GAME_FIELD_GOALS = 120
PLAUSIBLE_TRUE_SHOOTING = (0.35, 0.85)
# Free throws make the game stop-and-go, except the intentional fouls of a tight finish:
# those (last 3 minutes of regulation and overtime) are part of the drama and are not counted.
LATE_FOULS_FROM = REGULATION_PERIODS * QUARTER_SECONDS - 3 * 60


@dataclass(frozen=True)
class QuarterStats:
    """How a regulation quarter played out; compared with the same quarter of other games."""
    true_shooting: float | None  # both teams together
    close_share: float  # share of the quarter with the margin within QUARTER_CLOSE_MARGIN
    swings: int  # lead changes + ties
    wp_swing: float | None  # back-and-forth of win probability: total movement minus the net shift
    free_throws: int = 0  # attempts, without the intentional fouls of a tight finish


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
    true_shooting: float | None = None  # both teams together, whole game
    quarters: tuple[QuarterStats, ...] = ()  # regulation quarters 1-4
    free_throw_rate: float | None = None  # free throw attempts per field goal attempt, before the finish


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
    game_ts = true_shooting(plays)
    if game_ts is not None and (sum(p.points_attempted in (2, 3) for p in plays) < MIN_GAME_FIELD_GOALS
                                or not PLAUSIBLE_TRUE_SHOOTING[0] <= game_ts <= PLAUSIBLE_TRUE_SHOOTING[1]):
        game_ts = None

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
        true_shooting=game_ts,
        free_throw_rate=free_throw_rate(plays) if game_ts is not None else None,
        quarters=quarter_stats(plays, margins, times, with_shooting=game_ts is not None),
    )


def true_shooting(plays: list[Play]) -> float | None:
    """Points per shot, counting threes and free throws: PTS / (2 * (FGA + 0.44 * FTA))."""
    fga = sum(1 for p in plays if p.points_attempted in (2, 3))
    fta = sum(1 for p in plays if p.points_attempted == 1)
    if fga < MIN_FIELD_GOALS:
        return None
    points = sum(p.points_attempted for p in plays if p.is_shot and p.is_scoring)
    return points / (2 * (fga + 0.44 * fta))


def is_late_foul(play: Play) -> bool:
    return play.elapsed_seconds >= LATE_FOULS_FROM


def free_throw_rate(plays: list[Play]) -> float | None:
    early = [p for p in plays if not is_late_foul(p)]
    fga = sum(1 for p in early if p.points_attempted in (2, 3))
    return sum(1 for p in early if p.points_attempted == 1) / fga if fga else None


def quarter_stats(plays: list[Play], margins: list[int], times: list[float],
                  with_shooting: bool = True) -> tuple[QuarterStats, ...]:
    result = []
    for quarter in range(1, REGULATION_PERIODS + 1):
        idx = [i for i, p in enumerate(plays) if p.period == quarter]
        if len(idx) < 5:
            return ()
        span = max(times[idx[-1]] - times[idx[0]], 1.0)
        close = sum(times[b] - times[a] for a, b in zip(idx, idx[1:]) if abs(margins[a]) <= QUARTER_CLOSE_MARGIN)
        swings = sum(1 for a, b in zip(idx, idx[1:])
                     if (margins[a] * margins[b] < 0) or (margins[b] == 0 and margins[a] != 0))
        wps = [plays[i].home_win_prob for i in idx if plays[i].home_win_prob is not None]
        result.append(QuarterStats(
            true_shooting=true_shooting([plays[i] for i in idx])
            if with_shooting and sum(plays[i].points_attempted in (2, 3) for i in idx) >= 5 else None,
            close_share=close / span,
            swings=swings,
            # One team pulling away moves the win probability a lot, but in one direction: that is
            # a blowout taking shape, not drama. Only movement that comes back counts.
            wp_swing=(sum(abs(b - a) for a, b in zip(wps, wps[1:])) - abs(wps[-1] - wps[0]))
            if len(wps) >= len(idx) * 0.9 else None,
            free_throws=sum(1 for i in idx if plays[i].points_attempted == 1 and not is_late_foul(plays[i]))
            if with_shooting else 0,
        ))
    return tuple(result)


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
