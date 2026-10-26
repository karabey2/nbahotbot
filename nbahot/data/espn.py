"""ESPN public site API provider.

cdn.nba.com / stats.nba.com are geo-blocked from where the bot runs, ESPN is not.
Its game summary has play-by-play with running score, per-play win probability and box score.
"""

from __future__ import annotations

import time
from datetime import date, datetime
from typing import Any

import httpx

from nbahot.data.base import Game, GameDetail, Play, PlayerLine

BASE_URL = "https://site.api.espn.com/apis/site/v2/sports/basketball/nba"
STANDINGS_URL = "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) nbaHOT/0.1"


def parse_clock(value: str) -> float:
    """'11:42' -> 702.0, '45.3' -> 45.3 (seconds remaining in the period)."""
    if ":" in value:
        minutes, seconds = value.split(":", 1)
        return int(minutes) * 60 + float(seconds)
    return float(value)


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def parse_scoreboard(raw: dict[str, Any]) -> list[Game]:
    games = []
    for event in raw.get("events", []):
        competition = event["competitions"][0]
        sides = {c["homeAway"]: c["team"]["abbreviation"] for c in competition["competitors"]}
        games.append(
            Game(
                id=event["id"],
                start_utc=parse_time(event["date"]),
                home=sides["home"],
                away=sides["away"],
                is_final=competition["status"]["type"]["completed"],
                status=competition["status"]["type"].get("name", ""),
            )
        )
    return games


def parse_summary(raw: dict[str, Any]) -> GameDetail:
    header = raw["header"]
    competition = header["competitions"][0]
    team_abbr = {c["team"]["id"]: c["team"]["abbreviation"] for c in competition["competitors"]}
    sides = {c["homeAway"]: c["team"]["abbreviation"] for c in competition["competitors"]}

    game = Game(
        id=header["id"],
        start_utc=parse_time(competition["date"]),
        home=sides["home"],
        away=sides["away"],
        is_final=competition["status"]["type"]["completed"],
    )

    win_prob = {w["playId"]: w["homeWinPercentage"] for w in raw.get("winprobability", [])}
    plays = [
        Play(
            period=p["period"]["number"],
            clock_seconds=parse_clock(p["clock"]["displayValue"]),
            home_score=int(p["homeScore"]),
            away_score=int(p["awayScore"]),
            is_scoring=bool(p.get("scoringPlay")),
            team=team_abbr.get((p.get("team") or {}).get("id")),
            text=p.get("text", ""),
            wallclock=parse_time(p.get("wallclock")),
            home_win_prob=win_prob.get(p["id"]),
            points_attempted=int(p.get("pointsAttempted") or 0) if p.get("shootingPlay") else 0,
        )
        for p in raw.get("plays", [])
    ]

    return GameDetail(
        game=game,
        plays=plays,
        players=_parse_players(raw.get("boxscore", {}), raw.get("injuries", [])),
        end_utc=plays[-1].wallclock if plays and game.is_final else None,
        season_type=header.get("season", {}).get("type", 2),
        note=header.get("gameNote") or "",
    )


def _parse_players(boxscore: dict[str, Any], injuries: list[dict[str, Any]]) -> list[PlayerLine]:
    lines = []
    for team_block in boxscore.get("players", []):
        team = team_block["team"]["abbreviation"]
        for stat_group in team_block.get("statistics", []):
            names = stat_group.get("names") or stat_group.get("labels") or []
            for entry in stat_group.get("athletes", []):
                if "id" not in entry["athlete"]:  # e.g. a freshly signed player missing from ESPN's database
                    continue
                stats = dict(zip(names, entry.get("stats", [])))
                lines.append(
                    PlayerLine(
                        id=entry["athlete"]["id"],
                        name=entry["athlete"]["displayName"],
                        team=team,
                        played=not entry.get("didNotPlay", False) and bool(entry.get("stats")),
                        minutes=_int(stats.get("MIN")),
                        points=_int(stats.get("PTS")),
                        rebounds=_int(stats.get("REB")),
                        assists=_int(stats.get("AST")),
                        steals=_int(stats.get("STL")),
                        blocks=_int(stats.get("BLK")),
                    )
                )

    # Injured players are absent from the box score and only listed in the injury report.
    in_box = {line.id for line in lines}
    for team_block in injuries:
        team = team_block["team"]["abbreviation"]
        for injury in team_block.get("injuries", []):
            athlete = injury.get("athlete") or {}
            if "id" in athlete and athlete["id"] not in in_box:
                lines.append(PlayerLine(id=athlete["id"], name=athlete["displayName"], team=team, played=False))
    return lines


def _int(value: str | None) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


class EspnProvider:
    def __init__(self, client: httpx.Client | None = None, retries: int = 3) -> None:
        self._client = client or httpx.Client(timeout=20, headers={"User-Agent": USER_AGENT})
        self._retries = retries

    def fetch_scoreboard_raw(self, game_date: date) -> dict[str, Any]:
        return self._get("/scoreboard", {"dates": game_date.strftime("%Y%m%d")})

    def fetch_summary_raw(self, game_id: str) -> dict[str, Any]:
        return self._get("/summary", {"event": game_id})

    def fetch_standings(self) -> dict[str, tuple[int, int]]:
        """Current regular-season (wins, losses) of every team."""
        raw = self._get_url(STANDINGS_URL, {})
        result = {}
        for conference in raw.get("children", []):
            for entry in conference["standings"]["entries"]:
                stats = {s["name"]: s.get("value") for s in entry["stats"]}
                result[entry["team"]["abbreviation"]] = (int(stats.get("wins") or 0), int(stats.get("losses") or 0))
        return result

    def list_games(self, game_date: date) -> list[Game]:
        return parse_scoreboard(self.fetch_scoreboard_raw(game_date))

    def get_game_detail(self, game_id: str) -> GameDetail:
        return parse_summary(self.fetch_summary_raw(game_id))

    def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        return self._get_url(BASE_URL + path, params)

    def _get_url(self, url: str, params: dict[str, str]) -> dict[str, Any]:
        for attempt in range(1, self._retries + 1):
            try:
                response = self._client.get(url, params=params)
                response.raise_for_status()
                return response.json()
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt == self._retries:
                    raise
                time.sleep(2 * attempt)
        raise AssertionError("unreachable")
