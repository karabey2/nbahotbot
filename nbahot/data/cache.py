"""Compact on-disk cache of parsed games for season backfills.

A raw ESPN summary is ~400 KB, the compact gzipped form is a few KB.
Only what the scorer needs is kept (no play text, no per-play wallclock).
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime
from pathlib import Path

from nbahot.data.base import Game, GameDetail, Play, PlayerLine

CACHE_DIR = Path(__file__).resolve().parents[2] / "cache" / "espn"


def path_for(season: int, game_id: str) -> Path:
    return CACHE_DIR / str(season) / f"{game_id}.json.gz"


def save(detail: GameDetail, path: Path) -> None:
    g = detail.game
    data = {
        "id": g.id,
        "start": g.start_utc.isoformat(),
        "end": detail.end_utc.isoformat() if detail.end_utc else None,
        "home": g.home,
        "away": g.away,
        "final": g.is_final,
        "season_type": detail.season_type,
        "note": detail.note,
        "plays": [
            [p.period, p.clock_seconds, p.home_score, p.away_score, int(p.is_scoring), p.team, p.home_win_prob,
             p.points_attempted]
            for p in detail.plays
        ],
        "players": [
            [p.id, p.name, p.team, int(p.played), p.minutes, p.points, p.rebounds, p.assists, p.steals, p.blocks]
            for p in detail.players
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
    tmp.replace(path)


def load(path: Path) -> GameDetail:
    with gzip.open(path, "rt", encoding="utf-8") as f:
        data = json.load(f)
    game = Game(data["id"], datetime.fromisoformat(data["start"]), data["home"], data["away"], data["final"])
    # Older cache files have no shot attempts (7 fields per play).
    plays = [Play(period, clock, home, away, bool(scoring), team, "", None, wp, rest[0] if rest else 0)
             for period, clock, home, away, scoring, team, wp, *rest in data["plays"]]
    players = [PlayerLine(pid, name, team, bool(played), *stats)
               for pid, name, team, played, *stats in data["players"]]
    end = datetime.fromisoformat(data["end"]) if data["end"] else None
    return GameDetail(game, plays, players, end, data["season_type"], data["note"])


def load_season(season: int) -> list[GameDetail]:
    return [load(p) for p in sorted((CACHE_DIR / str(season)).glob("*.json.gz"))]
