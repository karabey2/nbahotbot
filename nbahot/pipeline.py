"""Shared steps of the nightly digest: which night to report, rating each game, digest entries."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import httpx
import yaml

from nbahot.data.base import Game, GameDetail
from nbahot.data.espn import EspnProvider
from nbahot.digest import DigestEntry, format_score
from nbahot.scoring.features import compute_features
from nbahot.scoring.personalize import personalize
from nbahot.scoring.scorer import rate
from nbahot.vk import ChannelVideo, find_video

ROOT = Path(__file__).resolve().parents[1]
FAVORITES_FILE = ROOT / "config" / "favorites.yaml"
ET = ZoneInfo("America/New_York")
MSK = ZoneInfo("Europe/Moscow")

NOTE_NO_DATA = "❔ нет данных"
NOTE_POSTPONED = "перенесён"
# A game that tipped off this close to the morning run was most likely not over by then.
LATE_GAME_WINDOW = timedelta(hours=3)


def load_favorites(path: Path = FAVORITES_FILE) -> dict[str, Any]:
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


def night_to_report(now: datetime) -> date:
    """US (Eastern) date of the games that were played last night.

    Shifting by 12 hours makes any morning or daytime run in Moscow point at the previous
    US evening, e.g. 08:00 MSK = 01:00 ET on Oct 26 -> games of Oct 25.
    """
    return (now.astimezone(ET) - timedelta(hours=12)).date()


def rate_game(detail: GameDetail, config: dict, favorites: dict, stars: set[str]) -> DigestEntry:
    rating = rate(compute_features(detail, stars), config)
    personal = personalize(rating, detail, favorites, config["tiers"])
    last = detail.plays[-1]
    return DigestEntry(detail.game, personal, format_score(last.away_score, last.home_score),
                       end_utc=detail.end_utc, favorite_team=is_favorite_team(detail.game, favorites))


def is_favorite_team(game: Game, favorites: dict) -> bool:
    return bool(set(favorites.get("teams") or []) & {game.home, game.away})


def collect_entries(provider: EspnProvider, night: date, config: dict, favorites: dict, stars: set[str],
                    pending_note: str) -> list[DigestEntry]:
    entries = []
    for game in provider.list_games(night):
        favorite = is_favorite_team(game, favorites)
        if game.is_postponed:
            entries.append(DigestEntry(game, note=NOTE_POSTPONED, favorite_team=favorite))
            continue
        if not game.is_final:
            entries.append(DigestEntry(game, note=pending_note, favorite_team=favorite))
            continue
        try:
            detail = provider.get_game_detail(game.id)
        except httpx.HTTPStatusError:  # ESPN has no summary for a few games
            detail = None
        if detail is None or not detail.plays:
            entries.append(DigestEntry(game, note=NOTE_NO_DATA, favorite_team=favorite))
            continue
        entries.append(rate_game(detail, config, favorites, stars))
    return entries


def morning_cutoff(night: date, morning_utc: time) -> datetime:
    """Moment of the morning run for a given US game date (it happens the next calendar day)."""
    return datetime.combine(night + timedelta(days=1), morning_utc, tzinfo=timezone.utc)


def select_late(entries: list[DigestEntry], cutoff: datetime) -> list[DigestEntry]:
    """What the late run reports: games the morning digest could not rate yet.

    Rated games count if they ended after the morning run. Games without a rating (still
    playing, no data) count if they tipped off late enough to have been unfinished then.
    Postponed games were already reported in the morning.
    """
    late_tip_off = cutoff - LATE_GAME_WINDOW
    return [e for e in entries
            if (e.rating and e.end_utc and e.end_utc >= cutoff)
            or (e.rating is None and e.note != NOTE_POSTPONED and e.game.start_utc >= late_tip_off)]


def attach_videos(entries: list[DigestEntry], videos: list[ChannelVideo]) -> list[DigestEntry]:
    """Add links to the full recording and highlights. Postponed games get none."""
    return [e if e.note == NOTE_POSTPONED else
            replace(e, recording_url=find_video(e.game, videos, "game"), highlights_url=find_video(e.game, videos, "highlights"))
            for e in entries]
