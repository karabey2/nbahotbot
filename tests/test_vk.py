from datetime import date, datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from nbahot.data.base import Game
from nbahot.digest import DigestEntry, format_digest
from nbahot.pipeline import NOTE_POSTPONED, attach_videos
from nbahot.vk import ChannelVideo, VkClient, VkError, find_video, parse_matchup, team_code, video_from

UTC = timezone.utc
TOKEN = "vk-SECRET-service-key"
TIP_OFF = datetime(2026, 10, 25, 0, 30, tzinfo=UTC)


@pytest.mark.parametrize("name, code", [
    ("Атланта", "ATL"), ("Новый Орлеан", "NO"), ("Нью-Орлеан", "NO"), ("Нью-Йорк", "NY"),
    ("Нью‑Йорк", "NY"), ("Сан Антонио", "SA"), ("Сан-Антонио", "SA"), ("Филадельфи", "PHI"),
    ("Голден Стэйт", "GS"), ("Клипперс", "LAC"), ("Лейкерс", "LAL"), ("Оклахома", "OKC"),
    ("Орландо", "ORL"), ("Юта", "UTAH"), ("Миннесота", "MIN"), ("Торонто", "TOR"),
])
def test_team_names_as_the_channel_writes_them(name, code):
    assert team_code(name) == code


def test_parse_matchup_puts_home_team_first():
    assert parse_matchup("Атланта — Хьюстон | Сезон НБА 2026/27 | 24.10.2026 | Взял Мяч") == ("ATL", "HOU")
    assert parse_matchup("ЧТО ТВОРИТ ЕГОР ДЁМИН?! | ДЕНВЕР ОТЫГРАЛСЯ") is None
    assert parse_matchup("Clip by @got_ball") is None


def test_video_kind_and_url():
    game = video_from({"owner_id": -202211208, "id": 456263478, "title": "Атланта — Хьюстон | Сезон НБА"}, 1761352000)
    highlights = video_from({"owner_id": -202211208, "id": 456263605,
                             "title": "Атланта — Хьюстон | Хайлайты: Обзор матча | Сезон НБА"}, 1761352000)
    assert game.kind == "game" and game.url == "https://vkvideo.ru/video-202211208_456263478"
    assert highlights.kind == "highlights"


def video(kind: str, posted: datetime, home="ATL", away="HOU", vid="1") -> ChannelVideo:
    return ChannelVideo(f"https://vkvideo.ru/video-1_{vid}", home, away, kind, posted)


def test_find_video_matches_teams_and_time_window():
    game = Game("g", TIP_OFF, "ATL", "HOU", True)
    videos = [
        video("game", TIP_OFF - timedelta(minutes=30), vid="right"),
        video("game", TIP_OFF - timedelta(days=2), vid="previous meeting"),
        video("game", TIP_OFF - timedelta(minutes=20), home="DAL", away="SA", vid="other game"),
        video("highlights", TIP_OFF + timedelta(hours=4), vid="hl"),
    ]
    assert find_video(game, videos, "game").endswith("right")
    assert find_video(game, videos, "highlights").endswith("hl")
    assert find_video(Game("x", TIP_OFF, "MIN", "LAL", True), videos, "game") is None


def test_token_goes_in_post_body_and_never_into_errors():
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        seen["body"] = parse_qs(request.content.decode())
        return httpx.Response(200, json={"error": {"error_code": 5, "error_msg": "User authorization failed"}})

    client = VkClient(TOKEN, httpx.Client(transport=httpx.MockTransport(handler)))
    with pytest.raises(VkError) as error:
        client.call("wall.get", owner_id=-1)
    assert TOKEN not in seen["url"] and seen["body"]["access_token"] == [TOKEN]
    assert "SECRET" not in str(error.value)


def test_network_error_hides_details():
    def handler(request):
        raise httpx.ConnectError(f"failed {request.content!r}")

    with pytest.raises(VkError) as error:
        VkClient(TOKEN, httpx.Client(transport=httpx.MockTransport(handler))).call("video.get")
    assert "SECRET" not in str(error.value) and error.value.__suppress_context__


def test_links_are_attached_and_rendered():
    videos = [video("game", TIP_OFF - timedelta(minutes=30), vid="rec"), video("highlights", TIP_OFF + timedelta(hours=3), vid="hl")]
    entries = attach_videos([
        DigestEntry(Game("g", TIP_OFF, "ATL", "HOU", False), note="⏳ оценка в 10:00"),
        DigestEntry(Game("p", TIP_OFF, "ATL", "HOU", False, "STATUS_POSTPONED"), note=NOTE_POSTPONED),
    ], videos)
    assert entries[0].recording_url.endswith("rec") and entries[0].highlights_url.endswith("hl")
    assert entries[1].recording_url is None
    text = format_digest(date(2026, 10, 25), entries[:1])
    assert '<a href="https://vkvideo.ru/video-1_rec">▶️</a>' in text
    assert '<a href="https://vkvideo.ru/video-1_hl">🎞</a>' in text
