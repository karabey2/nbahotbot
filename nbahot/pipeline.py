"""Shared steps of the nightly digest: which night to report, rating each game, digest entries."""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, timedelta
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
from nbahot.scoring.quarters import load_bounds, quarter_liveliness, start_quarter
from nbahot.scoring.scorer import explain, rate
from nbahot.scoring.standings import MatchupContext, Record, context_for, table_before_night
from nbahot.vk import ChannelVideo, find_video

ROOT = Path(__file__).resolve().parents[1]
FAVORITES_FILE = ROOT / "config" / "favorites.yaml"
PRIORS_FILE = ROOT / "config" / "team_priors.yaml"
DIGEST_FILE = ROOT / "config" / "digest.yaml"
ET = ZoneInfo("America/New_York")
MSK = ZoneInfo("Europe/Moscow")

NOTE_NO_DATA = "❔ нет данных"
NOTE_POSTPONED = "перенесён"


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


def load_priors(path: Path = PRIORS_FILE) -> dict[str, float]:
    if not path.exists():
        return {}
    return (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("win_pct") or {}


def load_digest_settings(path: Path = DIGEST_FILE) -> dict[str, Any]:
    settings = {"show_breakdown": False, "start_hint_min_tier": 2}
    if path.exists():
        settings.update(yaml.safe_load(path.read_text(encoding="utf-8")) or {})
    return settings


def rate_game(detail: GameDetail, config: dict, favorites: dict, stars: set[str],
              context: MatchupContext | None = None, settings: dict | None = None) -> DigestEntry:
    settings = settings or load_digest_settings()
    features = compute_features(detail, stars, context)
    rating = rate(features, config)
    personal = personalize(rating, detail, favorites, config["tiers"])

    bounds, spec = load_bounds(), config.get("quarters")
    start = 1
    if spec and personal.tier >= settings["start_hint_min_tier"]:
        start = start_quarter(features, bounds, spec)
    lively = quarter_liveliness(features, bounds, spec) if spec and bounds and len(features.quarters) == 4 else []
    breakdown = breakdown_text(features, rating, personal.score, personal.tier, config, lively) \
        if settings["show_breakdown"] else None

    last = detail.plays[-1]
    return DigestEntry(detail.game, personal, format_score(last.home_score, last.away_score),
                       end_utc=detail.end_utc, favorite_team=is_favorite_team(detail.game, favorites),
                       start_quarter=start, breakdown=breakdown)


COSMIC_REASONS_RU = {
    "walk_off": "победа на последних секундах", "miracle": "невероятный камбэк",
    "multi_ot": "несколько овертаймов", "historic_scoring": "70+ очков у игрока",
}


def breakdown_text(features, rating, personal_score: float, tier: int, config: dict, lively: list[float]) -> str:
    """'71 = концовка 24 · ход игры 30 · ... · четверти 3/5/8/9'. Spoiler material."""
    parts = explain(features, config)
    parts["любимцы"] = personal_score - rating.score
    shown = " · ".join(f"{name} {value:.0f}" for name, value in parts.items() if round(value) != 0)
    text = f"{personal_score:.0f} = {shown or '0'}"
    if sum(parts.values()) > personal_score + 0.5:
        text += " (выше 100 обрезается)"
    if lively:
        text += " · четверти " + "/".join(f"{x * 10:.0f}" for x in lively)
    if tier == 5 and rating.cosmic_reasons:
        text += " · 🚀 " + ", ".join(COSMIC_REASONS_RU.get(r, r) for r in rating.cosmic_reasons)
    return text


def is_favorite_team(game: Game, favorites: dict) -> bool:
    return bool(set(favorites.get("teams") or []) & {game.home, game.away})


def collect_entries(provider: EspnProvider, night: date, config: dict, favorites: dict, stars: set[str],
                    pending_note: str) -> list[DigestEntry]:
    games = provider.list_games(night)
    details: dict[str, GameDetail] = {}
    for game in games:
        if game.is_final and not game.is_postponed:
            try:
                detail = provider.get_game_detail(game.id)
            except httpx.HTTPStatusError:  # ESPN has no summary for a few games
                continue
            if detail.plays:
                details[game.id] = detail
    contexts = standings_contexts(provider, games, list(details.values()))

    entries = []
    for game in games:
        favorite = is_favorite_team(game, favorites)
        if game.is_postponed:
            entries.append(DigestEntry(game, note=NOTE_POSTPONED, favorite_team=favorite))
        elif not game.is_final:
            entries.append(DigestEntry(game, note=pending_note, favorite_team=favorite))
        elif game.id not in details:
            entries.append(DigestEntry(game, note=NOTE_NO_DATA, favorite_team=favorite))
        else:
            entries.append(rate_game(details[game.id], config, favorites, stars, contexts.get(game.id)))
    return entries


def standings_contexts(provider: EspnProvider, games: list[Game], night: list[GameDetail]) -> dict[str, MatchupContext]:
    """Standings before the night for every game; empty (no bonus) if ESPN standings are unavailable."""
    try:
        current = {team: Record(w, l) for team, (w, l) in provider.fetch_standings().items()}
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        print(f"standings unavailable, rating without them: {type(exc).__name__}")
        return {}
    table, priors = table_before_night(current, night), load_priors()
    return {g.id: context_for(g.home, g.away, table, priors) for g in games}


def attach_videos(entries: list[DigestEntry], videos: list[ChannelVideo]) -> list[DigestEntry]:
    """Add links to the full recording and highlights. Postponed games get none."""
    return [e if e.note == NOTE_POSTPONED else
            replace(e, recording_url=find_video(e.game, videos, "game"), highlights_url=find_video(e.game, videos, "highlights"))
            for e in entries]
