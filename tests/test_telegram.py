import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

from nbahot.data.base import Game
from nbahot.data.espn import parse_summary
from nbahot.digest import DigestEntry, format_digest
from nbahot.delivery import decide, is_loud, plain_text
from nbahot.digest import night_title
from nbahot.pipeline import NOTE_NO_DATA, NOTE_POSTPONED, collect_entries, night_to_report
from nbahot.scoring.personalize import PersonalRating
from nbahot.scoring.scorer import load_config
from nbahot.telegram import TelegramClient, TelegramError

TOKEN = "123456:SECRET-TOKEN"
UTC = timezone.utc


def client_with(handler) -> TelegramClient:
    return TelegramClient(TOKEN, httpx.Client(transport=httpx.MockTransport(handler)), retries=2)


# --- Telegram client

def test_send_message_uses_html_and_no_link_previews():
    seen = {}

    def handler(request):
        seen["path"] = request.url.path
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    client_with(handler).send_message(42, "<b>hi</b>")
    assert seen["path"].endswith("/sendMessage")
    assert seen["body"] == {"chat_id": 42, "text": "<b>hi</b>", "parse_mode": "HTML",
                            "link_preview_options": {"is_disabled": True}, "disable_notification": False}


def test_errors_never_contain_the_token():
    def handler(request):
        return httpx.Response(400, json={"ok": False, "description": "Bad Request: chat not found"})

    with pytest.raises(TelegramError) as error:
        client_with(handler).send_message(42, "x")
    assert "chat not found" in str(error.value)
    assert TOKEN not in str(error.value) and "SECRET" not in repr(error.value)


def test_network_errors_never_contain_the_token(monkeypatch):
    monkeypatch.setattr("nbahot.telegram.time.sleep", lambda s: None)

    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    with pytest.raises(TelegramError) as error:
        client_with(handler).get_me()
    assert "SECRET" not in str(error.value)
    assert error.value.__cause__ is None and error.value.__suppress_context__


def test_rate_limit_is_retried(monkeypatch):
    monkeypatch.setattr("nbahot.telegram.time.sleep", lambda s: None)
    responses = iter([
        httpx.Response(429, json={"ok": False, "description": "Too Many Requests", "parameters": {"retry_after": 1}}),
        httpx.Response(200, json={"ok": True, "result": {"message_id": 2}}),
    ])
    assert client_with(lambda request: next(responses)).send_message(1, "x") == {"message_id": 2}


def test_too_long_message_is_refused_before_sending():
    with pytest.raises(TelegramError):
        client_with(lambda request: pytest.fail("must not send")).send_message(1, "x" * 5000)


# --- which night, late run

@pytest.mark.parametrize("now, night", [
    (datetime(2026, 10, 26, 5, 0, tzinfo=UTC), date(2026, 10, 25)),   # 08:00 MSK, US on daylight time
    (datetime(2026, 10, 26, 7, 0, tzinfo=UTC), date(2026, 10, 25)),   # 10:00 MSK
    (datetime(2026, 12, 10, 5, 0, tzinfo=UTC), date(2026, 12, 9)),    # 08:00 MSK, US on standard time
    (datetime(2026, 12, 10, 12, 0, tzinfo=UTC), date(2026, 12, 9)),   # manual run in the afternoon
])
def test_night_to_report(now, night):
    assert night_to_report(now) == night


def rated(game_id: str, start: datetime, end: datetime, tier: int = 3) -> DigestEntry:
    game = Game(game_id, start, "HOM", "AWY", True)
    return DigestEntry(game, PersonalRating(tier, 50, (), (), ()), "100 : 99 ", end_utc=end)


def test_first_run_sends_later_runs_update_or_skip():
    night_of = date(2026, 10, 26)
    start = datetime(2026, 10, 25, 23, 0, tzinfo=UTC)
    pending = DigestEntry(Game("c", start, "MIN", "DEN", False), note="⏳ оценка появится здесь позже")
    done = rated("c", start, start + timedelta(hours=2))
    morning = plain_text(format_digest(night_of, [rated("a", start, start), pending]))
    later = plain_text(format_digest(night_of, [rated("a", start, start), done]))
    title = night_title(night_of)

    assert decide(None, title, morning) == "send"                     # nothing pinned yet
    assert decide("🏀 НБА · ночь на 25 октября · 8 матчей", title, morning) == "send"  # yesterday's pinned
    assert decide(morning, title, morning) == "skip"                  # nothing changed yet
    assert decide(morning, title, later) == "update"                  # a pending game got its tier
    assert decide(later, title, later) == "skip"                      # complete: never touched again


def test_only_strong_nights_or_favorites_make_a_sound():
    start = datetime(2026, 10, 25, 23, 0, tzinfo=UTC)
    assert not is_loud([rated("a", start, start, tier=3)])
    assert is_loud([rated("a", start, start, tier=4)])
    assert is_loud([DigestEntry(Game("b", start, "MIN", "DEN", False), note="⏳", favorite_team=True)])


def test_pin_and_edit_requests():
    calls = []

    def handler(request):
        calls.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": True})

    client = client_with(handler)
    client.send_message(1, "x", silent=True)
    client.pin_message(1, 7)
    client.edit_message(1, 7, "y")
    assert calls[0] == ("sendMessage", {"chat_id": 1, "text": "x", "parse_mode": "HTML",
                                        "link_preview_options": {"is_disabled": True}, "disable_notification": True})
    assert calls[1] == ("pinChatMessage", {"chat_id": 1, "message_id": 7, "disable_notification": True})
    assert calls[2][0] == "editMessageText" and calls[2][1]["message_id"] == 7


# --- collecting a night

class FakeProvider:
    def __init__(self, games, details):
        self.games, self.details = games, details

    def list_games(self, night):
        return self.games

    def fetch_standings(self):
        return {}

    def get_game_detail(self, game_id):
        if game_id not in self.details:
            raise httpx.HTTPStatusError("404", request=httpx.Request("GET", "https://x"), response=httpx.Response(404))
        return self.details[game_id]


def test_collect_entries_handles_every_game_state():
    detail = parse_summary(json.loads((Path(__file__).parent / "fixtures" / "espn_summary_401909860.json")
                                      .read_text(encoding="utf-8")))
    start = detail.game.start_utc
    games = [
        detail.game,
        Game("missing", start, "MIN", "LAL", True),
        Game("live", start, "BOS", "NY", False, "STATUS_IN_PROGRESS"),
        Game("pp", start, "MIA", "ORL", False, "STATUS_POSTPONED"),
    ]
    entries = collect_entries(FakeProvider(games, {detail.game.id: detail}), date(2026, 10, 24), load_config(),
                              {"teams": ["MIN"]}, set(), "⏳ оценка в 10:00")
    by_id = {e.game.id: e for e in entries}
    assert by_id[detail.game.id].rating is not None and by_id[detail.game.id].final_score
    assert by_id["missing"].note == NOTE_NO_DATA and by_id["missing"].is_favorite
    assert by_id["live"].note == "⏳ оценка в 10:00"
    assert by_id["pp"].note == NOTE_POSTPONED


def test_each_score_has_its_own_spoiler():
    start = datetime(2026, 10, 25, 23, 0, tzinfo=UTC)
    text = format_digest(date(2026, 10, 26), [
        rated("a", start, start + timedelta(hours=2)),
        rated("b", start + timedelta(hours=1), start + timedelta(hours=3)),
        DigestEntry(Game("c", start, "MIN", "DEN", False), note="⏳ оценка в 10:00", favorite_team=True),
    ], title_suffix=" · дополнение")
    assert text.count("<tg-spoiler>") == 2
    assert text.splitlines()[0] == "🏀 <b>НБА · ночь на 26 октября</b> · дополнение"
    pending = next(line for line in text.splitlines() if "Миннесота" in line)
    assert pending.startswith("⭐") and pending.endswith("⏳ оценка в 10:00")
    assert "<b>Без оценки</b>" in text
