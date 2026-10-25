"""Spoiler-free nightly digest text (Telegram HTML)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from html import escape

from nbahot.data.base import Game
from nbahot.scoring.personalize import PersonalRating

TIER_LABELS = {5: "🚀", 4: "🔥🔥🔥", 3: "🔥🔥", 2: "🔥", 1: "💤"}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря"]


@dataclass(frozen=True)
class DigestEntry:
    game: Game
    rating: PersonalRating | None = None  # None while the game is not rated
    final_score: str | None = None  # "112 : 108" (away : home), shown only under a spoiler
    note: str | None = None  # shown instead of a tier: still playing, no data, postponed
    end_utc: datetime | None = None
    favorite_team: bool = False  # known before the game ends, so pending games get ⭐ too
    recording_url: str | None = None  # full game (VK Video broadcast)
    highlights_url: str | None = None

    @property
    def is_favorite(self) -> bool:
        return self.favorite_team or bool(self.rating and self.rating.is_favorite)


def format_score(away: int, home: int) -> str:
    # Fixed width, so the size of the spoiler block does not hint at a low- or high-scoring game.
    return f"{away:>3} : {home:<3}"


def format_digest(night_of: date, entries: list[DigestEntry], title_suffix: str = "") -> str:
    """`night_of` is the Moscow date the games were played into, e.g. 26 for the night of 25→26."""
    title = f"🏀 <b>НБА, ночь на {night_of.day} {MONTHS[night_of.month - 1]}</b>{title_suffix}"
    if not entries:
        return f"{title}\n\nМатчей не было."

    lines = [title, ""]
    # Favorites first, then by tip-off. Never by rating: the order must not hint at anything.
    for entry in sorted(entries, key=lambda e: (not e.is_favorite, e.game.start_utc)):
        star = "⭐ " if entry.is_favorite else ""
        label = TIER_LABELS[entry.rating.tier] if entry.rating else escape(entry.note or "")
        line = f"{star}<code>{entry.game.away + ' — ' + entry.game.home:<12}</code> {label}"
        if entry.recording_url:
            line += f'  <a href="{escape(entry.recording_url)}">▶️</a>'
        if entry.highlights_url:
            line += f'  <a href="{escape(entry.highlights_url)}">🎞</a>'
        if entry.final_score:
            # One spoiler per game: revealing one score must not reveal the others.
            line += f"  <tg-spoiler>{escape(entry.final_score)}</tg-spoiler>"
        if entry.rating and entry.rating.missing_players:
            line += f"  <i>(без {escape(', '.join(entry.rating.missing_players))})</i>"
        lines.append(line)
    return "\n".join(lines)
