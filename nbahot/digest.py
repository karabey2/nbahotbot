"""Spoiler-free nightly digest text (Telegram HTML).

Games are grouped by tier: the tier is visible anyway, so the grouping reveals nothing more.
Inside a group favorites go first, then games by tip-off time.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from html import escape

from nbahot.data.base import Game
from nbahot.scoring.personalize import PersonalRating
from nbahot.teams import ru_name

TIERS = {
    5: ("🚀", "Космос"),
    4: ("🔥🔥🔥", "Обязательно к просмотру"),
    3: ("🔥🔥", "Хороший матч"),
    2: ("🔥", "Хватит обзора"),
    1: ("💤", "Можно пропустить"),
}
TIER_LABELS = {tier: emoji for tier, (emoji, _) in TIERS.items()}
MONTHS = ["января", "февраля", "марта", "апреля", "мая", "июня",
          "июля", "августа", "сентября", "октября", "ноября", "декабря"]
INDENT = "      "


@dataclass(frozen=True)
class DigestEntry:
    game: Game
    rating: PersonalRating | None = None  # None while the game is not rated
    final_score: str | None = None  # "112 : 108" (home : away), shown only under a spoiler
    note: str | None = None  # shown instead of a tier: still playing, no data, postponed
    end_utc: datetime | None = None
    favorite_team: bool = False  # known before the game ends, so pending games get ⭐ too
    recording_url: str | None = None  # full game (VK Video broadcast)
    highlights_url: str | None = None
    start_quarter: int = 1  # suggest skipping dull opening quarters
    breakdown: str | None = None  # what the score is made of; shown only under a spoiler

    @property
    def is_favorite(self) -> bool:
        return self.favorite_team or bool(self.rating and self.rating.is_favorite)


def format_score(home: int, away: int) -> str:
    # Fixed width, so the size of the spoiler block does not hint at a low- or high-scoring game.
    return f"{home:>3} : {away:<3}"


def games_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "матч"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "матча"
    return "матчей"


def format_game(entry: DigestEntry, with_note: bool = False) -> str:
    star = "⭐ " if entry.is_favorite else ""
    title = f"{star}{escape(ru_name(entry.game.home))} — {escape(ru_name(entry.game.away))}"
    if entry.rating and entry.rating.missing_players:
        title += f" · <i>без {escape(', '.join(entry.rating.missing_players))}</i>"
    if with_note and entry.note:
        title += f" · {escape(entry.note)}"

    details = []
    if entry.recording_url:
        details.append(f'<a href="{escape(entry.recording_url)}">запись</a>')
    if entry.highlights_url:
        details.append(f'<a href="{escape(entry.highlights_url)}">обзор</a>')
    if entry.start_quarter > 1:
        details.append(f"с {entry.start_quarter}-й четверти")
    if entry.final_score:
        # One spoiler per game: revealing one score must not reveal the others.
        details.append(f"<tg-spoiler>{escape(entry.final_score)}</tg-spoiler>")
    return title + (f"\n{INDENT}" + " · ".join(details) if details else "")


def night_title(night_of: date) -> str:
    """Plain first words of a night's digest; also identifies the pinned digest of that night."""
    return f"🏀 НБА · ночь на {night_of.day} {MONTHS[night_of.month - 1]}"


def format_digest(night_of: date, entries: list[DigestEntry], title_suffix: str = "",
                  thresholds: list[float] | None = None) -> str:
    """With `thresholds`, games that carry a breakdown get the "🔍 Разбор оценок" block."""
    """`night_of` is the Moscow date the games were played into, e.g. 26 for the night of 25→26."""
    suffix = title_suffix or (f" · {len(entries)} {games_word(len(entries))}" if entries else "")
    emoji, words = night_title(night_of).split(" ", 1)
    title = f"{emoji} <b>{words}</b>{suffix}"
    if not entries:
        return f"{title}\n\nМатчей не было."

    def order(e: DigestEntry):
        return not e.is_favorite, e.game.start_utc

    sections = [title]
    for tier, (emoji, name) in sorted(TIERS.items(), reverse=True):
        group = sorted((e for e in entries if e.rating and e.rating.tier == tier), key=order)
        if group:
            sections.append(f"{emoji} <b>{name}</b>\n" + "\n".join(format_game(e) for e in group))
    unrated = sorted((e for e in entries if not e.rating), key=order)
    if unrated:
        sections.append("<b>Без оценки</b>\n" + "\n".join(format_game(e, with_note=True) for e in unrated))
    explained = [e for e in entries if e.breakdown]
    if thresholds and explained:
        sections.append(format_breakdown(explained, thresholds))
    return "\n\n".join(sections)


def format_breakdown(entries: list[DigestEntry], thresholds: list[float]) -> str:
    """Collapsed block, every game under its own spoiler: the parts reveal how the game went."""
    legend = " · ".join(f"{TIER_LABELS[tier]} {t:.0f}" for tier, t in zip(range(2, 6), thresholds))
    lines = ["🔍 <b>Разбор оценок</b>", f"пороги: {legend}"]
    for e in sorted(entries, key=lambda e: e.game.start_utc):
        lines.append(f"{escape(ru_name(e.game.home))} — {escape(ru_name(e.game.away))}: "
                     f"<tg-spoiler>{escape(e.breakdown)}</tg-spoiler>")
    return "<blockquote expandable>" + "\n".join(lines) + "</blockquote>"
