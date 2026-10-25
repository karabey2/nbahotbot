import json
from pathlib import Path

import pytest

from nbahot.data.espn import parse_clock, parse_summary

FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("espn_summary_*.json"))


def load(path: Path):
    return parse_summary(json.loads(path.read_text(encoding="utf-8")))


@pytest.mark.parametrize("value, expected", [("11:42", 702.0), ("0:05", 5.0), ("45.3", 45.3), ("0.0", 0.0)])
def test_parse_clock(value, expected):
    assert parse_clock(value) == expected


@pytest.mark.parametrize("path", FIXTURES, ids=lambda p: p.stem)
def test_summary_is_consistent(path):
    detail = load(path)

    assert detail.game.is_final
    assert detail.periods >= 4
    assert detail.end_utc is not None and detail.end_utc > detail.game.start_utc

    # Assertions only compare counts and booleans so a failing test never prints a score.
    plays = detail.plays
    assert len(plays) > 300
    pairs = list(zip(plays, plays[1:]))
    # ESPN occasionally rescinds already credited points, so scores may drop by a few points.
    big_score_drops = sum(
        cur.home_score < prev.home_score - 3 or cur.away_score < prev.away_score - 3 for prev, cur in pairs
    )
    clock_going_back = sum(cur.elapsed_seconds < prev.elapsed_seconds for prev, cur in pairs)
    bad_win_prob = sum(not 0 <= p.home_win_prob <= 1 for p in plays if p.home_win_prob is not None)
    assert big_score_drops == 0
    assert clock_going_back == 0
    assert bad_win_prob == 0

    teams = {detail.game.home, detail.game.away}
    assert {p.team for p in detail.players} == teams
    assert sum(p.played for p in detail.players) >= 16


def test_cache_round_trip_keeps_features(tmp_path):
    from nbahot.data import cache
    from nbahot.scoring.features import compute_features

    reference = Path(__file__).parent / "fixtures" / "reference" / "espn_summary_401772989.json"
    detail = load(reference)
    path = tmp_path / "game.json.gz"
    cache.save(detail, path)
    restored = cache.load(path)

    assert restored.game == detail.game
    assert restored.players == detail.players
    assert restored.note == detail.note == "East Finals - Game 1"
    assert compute_features(restored) == compute_features(detail)


def test_injured_player_listed_as_not_played():
    detail = load(Path(__file__).parent / "fixtures" / "espn_summary_401909855.json")
    lebron = next(p for p in detail.players if p.id == "1966")
    assert lebron.team == "PHI"
    assert not lebron.played
