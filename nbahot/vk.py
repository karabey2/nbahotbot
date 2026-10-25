"""Links to full-game recordings and highlights on the VK Video channel "Взял Мяч" (vkvideo.ru/@got_ball).

The channel posts every live broadcast about half an hour before tip-off ("Атланта — Хьюстон |
Сезон НБА ... | Взял Мяч"); after the game the broadcast stays as a full recording. Highlights
("... | Хайлайты: Обзор матча | ...") are uploaded 1-3 hours after the game. Titles are written
before the result is known and start with "<home> — <away>"; only the link reaches the digest.

Requests go as POST form data, so the token never appears in a URL, a log or a traceback.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx

from nbahot.data.base import Game

API_URL = "https://api.vk.com/method/"
API_VERSION = "5.199"
CHANNEL_ID = 202211208  # «Взял Мяч | Трансляции матчей НБА в России»

# Stems of team names as the channel writes them (several spellings exist: "Новый Орлеан" and
# "Нью-Орлеан", "Сан Антонио", even "Филадельфи"). "орлеан" must be checked before "нью йорк".
TEAM_STEMS = [
    ("орлеан", "NO"), ("нью йорк", "NY"), ("атлант", "ATL"), ("бостон", "BOS"), ("бруклин", "BKN"),
    ("вашингтон", "WSH"), ("голден", "GS"), ("даллас", "DAL"), ("денвер", "DEN"), ("детройт", "DET"),
    ("индиан", "IND"), ("кливленд", "CLE"), ("клипперс", "LAC"), ("лейкерс", "LAL"), ("майами", "MIA"),
    ("мемфис", "MEM"), ("милуоки", "MIL"), ("миннесот", "MIN"), ("оклахом", "OKC"), ("орландо", "ORL"),
    ("портленд", "POR"), ("сакраменто", "SAC"), ("сан антонио", "SA"), ("торонто", "TOR"),
    ("филадельф", "PHI"), ("финикс", "PHX"), ("хьюстон", "HOU"), ("чикаго", "CHI"), ("шарлотт", "CHA"),
    ("юта", "UTAH"),
]
# Live broadcasts are posted up to ~1.5 h before tip-off; allow some slack both ways.
BROADCAST_WINDOW = (timedelta(hours=-3), timedelta(hours=1))
HIGHLIGHTS_WINDOW = (timedelta(hours=0), timedelta(hours=14))


class VkError(RuntimeError):
    pass


@dataclass(frozen=True)
class ChannelVideo:
    url: str
    home: str
    away: str
    kind: str  # "game" (live broadcast / full recording) or "highlights"
    posted_utc: datetime


def team_code(name: str) -> str | None:
    name = re.sub(r"[\s\-‐-‒ ]+", " ", name.lower().replace("ё", "е")).strip()
    return next((code for stem, code in TEAM_STEMS if stem in name), None)


def parse_matchup(title: str) -> tuple[str, str] | None:
    """'Атланта — Хьюстон | Сезон НБА ...' -> ('ATL', 'HOU'), home team first."""
    parts = re.split(r"\s+[—–-]\s+", title.split("|")[0].strip())
    if len(parts) != 2:
        return None
    home, away = team_code(parts[0]), team_code(parts[1])
    return (home, away) if home and away and home != away else None


def video_from(raw: dict[str, Any], posted: int) -> ChannelVideo | None:
    title = raw.get("title") or ""
    matchup = parse_matchup(title)
    if matchup is None:
        return None
    kind = "highlights" if "хайлайт" in title.lower() or "обзор" in title.lower() else "game"
    url = f"https://vkvideo.ru/video{raw['owner_id']}_{raw['id']}"
    return ChannelVideo(url, matchup[0], matchup[1], kind, datetime.fromtimestamp(posted, timezone.utc))


class VkClient:
    def __init__(self, token: str, client: httpx.Client | None = None) -> None:
        self._token = token
        self._client = client or httpx.Client(timeout=30)

    def call(self, method: str, **params: Any) -> Any:
        try:
            response = self._client.post(API_URL + method, data={**params, "access_token": self._token, "v": API_VERSION})
            data = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise VkError(f"{method}: {type(exc).__name__}") from None
        if "error" in data:
            raise VkError(f"{method}: {data['error'].get('error_code')} {data['error'].get('error_msg')}")
        return data["response"]

    def channel_videos(self, owner_id: int = CHANNEL_ID, wall_pages: int = 2) -> list[ChannelVideo]:
        """Recent broadcasts (from wall posts) and highlights (from the video list)."""
        videos = []
        for page in range(wall_pages):
            for post in self.call("wall.get", owner_id=-owner_id, count=100, offset=100 * page)["items"]:
                for attachment in post.get("attachments", []):
                    if attachment.get("type") == "video":
                        video = video_from(attachment["video"], post["date"])
                        if video and video.kind == "game":
                            videos.append(video)
        for raw in self.call("video.get", owner_id=-owner_id, count=200)["items"]:
            video = video_from(raw, raw["date"])
            if video and video.kind == "highlights":
                videos.append(video)
        return videos


def find_video(game: Game, videos: list[ChannelVideo], kind: str) -> str | None:
    lo, hi = BROADCAST_WINDOW if kind == "game" else HIGHLIGHTS_WINDOW
    candidates = [v for v in videos
                  if v.kind == kind and {v.home, v.away} == {game.home, game.away}
                  and game.start_utc + lo <= v.posted_utc <= game.start_utc + hi]
    if not candidates:
        return None
    return min(candidates, key=lambda v: abs(v.posted_utc - game.start_utc)).url
