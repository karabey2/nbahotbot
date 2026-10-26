import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

from nbahot.data.base import Game, GameDetail, Play, PlayerLine
from nbahot.data.espn import parse_summary
from nbahot.digest import DigestEntry, format_digest
from nbahot.scoring.features import clean_scores, compute_features
from nbahot.scoring.personalize import PersonalRating, personalize
from nbahot.scoring.scorer import Rating, final_tier, load_config, normalize, rate

REFERENCE = Path(__file__).parent / "fixtures" / "reference"
CONFIG = load_config()
START = datetime(2026, 1, 1, tzinfo=timezone.utc)

# Historical games (past seasons) with a known reputation.
CLASSICS = {
    "401768050": "2025 R1 G5 MIL@IND: OT, 7 down in the last 40 seconds",
    "401772989": "2025 ECF G1 IND@NY: 14 down with under 3 minutes, OT",
    "401769740": "2025 R2 G2 IND@CLE: late comeback, winner in the last second",
    "401766122": "2025 Finals G1 IND@OKC: winner with 0.3 seconds left",
    "400878160": "2016 Finals G7 CLE@GS (no win probability in data)",
}
BLOWOUTS = ["401704784", "401704787", "401704793"]


def reference(game_id: str) -> GameDetail:
    return parse_summary(json.loads((REFERENCE / f"espn_summary_{game_id}.json").read_text(encoding="utf-8")))


def synthetic(timeline: list[tuple[float, int, int]], players: list[PlayerLine] | None = None) -> GameDetail:
    """Regulation game from (elapsed seconds, home score, away score) points."""
    plays = []
    for elapsed, home, away in timeline:
        period = min(int(elapsed // 720) + 1, 4)
        plays.append(Play(period, period * 720 - elapsed, home, away, True, None, "", None))
    game = Game("test", START, "HOM", "AWY", True)
    return GameDetail(game, plays, players or [])


# --- features

def test_clean_scores_drops_rescinded_points():
    assert clean_scores([0, 2, 2, 1, 3]) == [0, 1, 1, 1, 3]


def test_rescinded_basket_is_not_a_lead_change():
    # away briefly "leads" 3:2 thanks to a basket that is later rescinded
    detail = synthetic([(0, 0, 0), (60, 2, 0), (120, 2, 3), (130, 2, 1), (2880, 30, 10)])
    assert compute_features(detail).swings == 0


def test_wire_to_wire_blowout():
    detail = synthetic([(0, 0, 0), (60, 2, 0), (1500, 60, 40), (2880, 120, 90)])
    f = compute_features(detail)
    assert f.swings == 0
    assert f.final_margin == 30
    assert f.decisive_seconds == 2880 - 60
    assert f.wp_movement is None


def test_retaking_the_lead_after_a_tie_is_decisive():
    detail = synthetic([(0, 0, 0), (60, 2, 0), (2800, 100, 100), (2878, 102, 100), (2880, 102, 100)])
    f = compute_features(detail)
    assert f.decisive_seconds == 2
    assert f.clutch_swings == 1


def test_winner_max_deficit():
    detail = synthetic([(0, 0, 0), (600, 0, 20), (2880, 101, 99)])
    assert compute_features(detail).winner_max_deficit == 20


# --- scorer

def test_normalize():
    assert normalize(5, 0, 10) == 0.5
    assert normalize(20, 15, 1) == 0.0  # lower is better, above lo
    assert normalize(1, 15, 1) == 1.0
    assert normalize(0.003, 0.5, 0.003, "log") == 1.0


def test_tier_five_requires_an_exceptional_event():
    f = compute_features(synthetic([(0, 0, 0), (2880, 101, 99)]))
    config = {**CONFIG, "tiers": [0, 0, 0, 0], "cosmic": {}}  # every score qualifies for tier 5 by points
    assert rate(f, config).tier == 4


def test_missing_win_probability_renormalizes_weights():
    rating = rate(compute_features(reference("400878160")), CONFIG)
    assert rating.tier >= 4


@pytest.mark.parametrize("game_id", CLASSICS, ids=CLASSICS.get)
def test_classics_are_must_watch(game_id):
    assert rate(compute_features(reference(game_id)), CONFIG).tier >= 4


@pytest.mark.parametrize("game_id", BLOWOUTS)
def test_blowouts_are_at_most_highlights(game_id):
    # A blowout can reach 🔥 ("хватит обзора") through great shooting, never more.
    assert rate(compute_features(reference(game_id)), CONFIG).tier <= 2


def test_classics_outscore_blowouts():
    classic = min(rate(compute_features(reference(g)), CONFIG).score for g in CLASSICS)
    blowout = max(rate(compute_features(reference(g)), CONFIG).score for g in BLOWOUTS)
    assert classic > blowout + 30


def test_historic_scoring_lifts_an_ordinary_game():
    # Luka Doncic, 73 points, 2024-01-26
    rating = rate(compute_features(reference("401585262")), CONFIG)
    assert rating.score - rating.game_score >= 20
    assert "historic_scoring" in rating.cosmic_reasons


# --- stars

STAR_LINES = [
    PlayerLine("10", "Star A", "HOM", True, points=44, rebounds=10, assists=11),
    PlayerLine("11", "Star B", "AWY", True, points=20),
    PlayerLine("12", "Star C", "AWY", False),
    PlayerLine("13", "Role player", "AWY", True, points=50),
]


def test_star_features_count_only_stars_who_played():
    detail = synthetic([(0, 0, 0), (2880, 120, 90)], STAR_LINES)
    f = compute_features(detail, {"10", "11", "12"})
    assert f.stars_played == 2
    assert f.best_star_points == 44  # the role player's 50 is not a star performance
    assert f.star_triple_doubles == 1


def test_star_bonus_is_small_and_capped():
    detail = synthetic([(0, 0, 0), (2880, 120, 90)], STAR_LINES)
    plain = rate(compute_features(detail), CONFIG)
    starry = rate(compute_features(detail, {"10", "11", "12"}), CONFIG)
    assert 0 < starry.score - plain.score <= CONFIG["stars"]["max"]
    assert starry.soft_bonus == pytest.approx(starry.score - plain.score)


def test_star_bonus_never_makes_a_game_cosmic():
    t5 = CONFIG["tiers"][-1]
    rating = Rating(t5 + 2, 0, 50, ("walk_off",), soft_bonus=5)  # cosmic only thanks to stars
    assert final_tier(rating, CONFIG["tiers"]) == 4
    assert final_tier(Rating(t5 + 2, 0, 50, ("walk_off",), soft_bonus=1), CONFIG["tiers"]) == 5


# --- personalization

FAVORITES = {
    "teams": ["HOM"],
    "players": [{"name": "Star", "espn_id": 1}, {"name": "Hurt", "espn_id": 2}],
    "bonus": {"team": 10, "player": 6, "max_total": 15},
}
PLAYERS = [
    PlayerLine("1", "Star", "AWY", played=True, points=3),
    PlayerLine("2", "Hurt", "HOM", played=False),
]


def test_favorites_bonus_is_capped_and_lists_absent_players():
    detail = synthetic([(0, 0, 0), (2880, 120, 90)], PLAYERS)
    personal = personalize(Rating(30, 2, 30, ()), detail, FAVORITES, CONFIG["tiers"])
    assert personal.score == 45
    assert personal.favorite_teams == ("HOM",)
    assert personal.favorite_players == ("Star",)
    assert personal.missing_players == ("Hurt",)


def test_bonus_never_makes_a_game_cosmic():
    detail = synthetic([(0, 0, 0), (2880, 120, 90)], PLAYERS)
    personal = personalize(Rating(80, 4, 80, ()), detail, FAVORITES, CONFIG["tiers"])
    assert personal.score >= CONFIG["tiers"][-1]
    assert personal.tier == 4


def test_bonus_does_not_depend_on_player_stats():
    quiet = synthetic([(0, 0, 0), (2880, 120, 90)], [PlayerLine("1", "Star", "AWY", True, points=0)])
    loud = synthetic([(0, 0, 0), (2880, 120, 90)], [PlayerLine("1", "Star", "AWY", True, points=60)])
    rating = Rating(30, 2, 30, ())
    assert personalize(rating, quiet, FAVORITES, CONFIG["tiers"]) == personalize(rating, loud, FAVORITES, CONFIG["tiers"])


# --- digest

def entry(home, away, hour, tier, favorite=False, score=None):
    game = Game(f"{away}{home}", START + timedelta(hours=hour), home, away, True)
    rating = PersonalRating(tier, 0, (home,) if favorite else (), (), ())
    return DigestEntry(game, rating, score)


def test_digest_groups_by_tier_favorites_first_and_hides_scores():
    text = format_digest(date(2026, 10, 26), [
        entry("BOS", "LAL", 2, 1, score="130 : 90 "),
        entry("MIA", "NY", 1, 5, score="100 : 101"),
        entry("DEN", "SA", 0, 3, score=" 98 : 99 "),
        entry("MIN", "DEN", 3, 3, favorite=True, score=" 99 : 98 "),
    ])
    lines = text.splitlines()
    assert lines[0] == "🏀 <b>НБА · ночь на 26 октября</b> · 4 матча"
    headers = [line for line in lines if line.startswith(("🚀", "🔥", "💤"))]
    assert headers == ["🚀 <b>Космос</b>", "🔥🔥 <b>Хороший матч</b>", "💤 <b>Можно пропустить</b>"]
    good = lines[lines.index("🔥🔥 <b>Хороший матч</b>") + 1:]
    assert good[0] == "⭐ Миннесота Тимбервулвз — Денвер Наггетс"  # favorite first despite the later tip-off
    assert good[2] == "Денвер Наггетс — Сан-Антонио Спёрс"
    assert "Майами Хит — Нью-Йорк Никс" in text  # home team first
    body = re.sub(r"<tg-spoiler>.*?</tg-spoiler>", "", text.split("\n", 1)[1])
    assert not re.search(r"\d", body)
    assert text.count("<tg-spoiler>") == 4


# --- Hall of Fame probability table

def test_hof_table_parsing_and_espn_matching():
    from nbahot.scoring.stars import match_to_espn, parse_hof_table

    table = parse_hof_table("Rk,Player,HOF Prob\n1,LeBron James,100.0%\n2,Nikola Jokić*,99.5%\n"
                            "Rk,Player,HOF Prob\n3,Jaren Jackson Jr.,0.12\n4,Retired Guy,60%\n")
    assert table == [("LeBron James", 1.0), ("Nikola Jokić", pytest.approx(0.995)),
                     ("Jaren Jackson Jr.", 0.12), ("Retired Guy", 0.6)]

    players = [PlayerLine("1966", "LeBron James", "HOM", True), PlayerLine("3112335", "Nikola Jokic", "AWY", True),
               PlayerLine("4277961", "Jaren Jackson Jr", "AWY", True)]
    matched, missing = match_to_espn([name for name, _ in table], [synthetic([(0, 0, 0), (2880, 1, 0)], players)])
    assert matched["Nikola Jokić"] == ("3112335", "Nikola Jokic")
    assert matched["Jaren Jackson Jr."][0] == "4277961"
    assert missing == ["Retired Guy"]


# --- standings before the game

def finished(game_id: str, hour: int, home: str, away: str, home_wins: bool, season_type: int = 2) -> GameDetail:
    plays = [Play(1, 720, 0, 0, False, None, "", None), Play(4, 0, 101 if home_wins else 99, 100, True, None, "", None)]
    return GameDetail(Game(game_id, START + timedelta(hours=hour), home, away, True), plays, season_type=season_type)


def test_history_contexts_use_records_before_each_game():
    from nbahot.scoring.standings import history_contexts

    games = [finished("g1", 0, "BOS", "NY", True), finished("g2", 24, "BOS", "MIA", True), finished("g3", 48, "NY", "BOS", False)]
    contexts = history_contexts(games, priors={})
    assert contexts["g1"].home_pct == 0.5 and contexts["g1"].min_games == 0
    assert contexts["g3"].away_pct == pytest.approx((2 + 5) / 12)  # BOS 2-0 before g3, pulled towards 0.5
    assert contexts["g3"].away_rank == 1


def test_live_standings_take_last_night_back_out():
    from nbahot.scoring.standings import Record, table_before_night

    current = {"BOS": Record(10, 3), "NY": Record(6, 7)}
    table = table_before_night(current, [finished("g", 0, "NY", "BOS", home_wins=False)])
    assert table == {"BOS": Record(9, 3), "NY": Record(6, 6)}


def test_race_needs_late_season_same_conference_and_same_zone():
    from nbahot.scoring.standings import MatchupContext, is_race

    late = MatchupContext(0.55, 0.54, home_rank=7, away_rank=6, min_games=70)
    assert is_race(late, "MIA", "ORL")
    assert not is_race(late, "MIA", "DEN")  # different conferences
    assert not is_race(MatchupContext(0.55, 0.54, 7, 6, min_games=40), "MIA", "ORL")  # too early
    assert not is_race(MatchupContext(0.7, 0.3, 1, 14, min_games=70), "MIA", "ORL")  # leader vs bottom


def test_matchup_bonus_is_regular_season_only_and_never_cosmic():
    from nbahot.scoring.scorer import matchup_bonus
    from nbahot.scoring.standings import MatchupContext

    strong = MatchupContext(0.72, 0.70, 1, 2, min_games=70)
    detail = synthetic([(0, 0, 0), (2880, 101, 99)])
    regular = compute_features(detail, context=strong)
    assert matchup_bonus(regular, CONFIG) == CONFIG["matchup"]["max"]
    playoff = compute_features(GameDetail(detail.game, detail.plays, season_type=3), context=strong)
    assert matchup_bonus(playoff, CONFIG) == 0
    weak = compute_features(detail, context=MatchupContext(0.72, 0.40, 1, 14, min_games=70))
    assert matchup_bonus(weak, CONFIG) == 0
    assert rate(regular, CONFIG).soft_bonus >= CONFIG["matchup"]["max"]


# --- shooting efficiency, quarters, breakdown

def shot(period: int, clock: float, home: int, away: int, attempted: int, made: bool) -> Play:
    return Play(period, clock, home, away, made, "HOM", "", None, None, attempted)


def test_true_shooting_counts_threes_and_free_throws():
    from nbahot.scoring.features import true_shooting

    plays = [shot(1, 700 - i, 0, 0, 2, i % 2 == 0) for i in range(10)]  # 5/10 twos = 10 points
    plays += [shot(1, 600, 0, 0, 3, True), shot(1, 590, 0, 0, 1, True), shot(1, 590, 0, 0, 1, False)]
    # 10 + 3 + 1 = 14 points on 11 FGA and 2 FTA: 14 / (2 * (11 + 0.88))
    assert true_shooting(plays) == pytest.approx(14 / (2 * 11.88))
    assert true_shooting(plays[:5]) is None  # too few shots: efficiency unknown


def test_start_quarter_skips_dull_openings_only_before_a_lively_rest():
    from nbahot.scoring.features import Features, QuarterStats
    from nbahot.scoring.quarters import start_quarter

    bounds = {q: {"true_shooting": [0.5, 0.65], "close_share": [0.0, 1.0]} for q in range(1, 5)}
    spec = {"weights": {"true_shooting": 0.6, "close_share": 0.4}, "dull_below": 0.3, "rest_at_least": 0.5}
    base = compute_features(synthetic([(0, 0, 0), (2880, 101, 99)]))

    def with_quarters(*pairs):
        quarters = tuple(QuarterStats(ts, close, 0, None) for ts, close in pairs)
        return Features(**{**base.__dict__, "quarters": quarters})

    brick_start = with_quarters((0.45, 0.1), (0.5, 0.2), (0.62, 0.9), (0.66, 1.0))
    assert start_quarter(brick_start, bounds, spec) == 3
    good_all_along = with_quarters((0.6, 0.8), (0.6, 0.8), (0.6, 0.8), (0.6, 0.8))
    assert start_quarter(good_all_along, bounds, spec) == 1
    dull_all_along = with_quarters((0.45, 0.1), (0.45, 0.1), (0.45, 0.1), (0.5, 0.3))
    assert start_quarter(dull_all_along, bounds, spec) == 1  # nothing worth skipping to
    assert start_quarter(base, bounds, spec) == 1  # no quarter data

    from nbahot.scoring.quarters import watch_hint
    soft = {**spec, "soft_gain": 0.15}
    assert watch_hint(brick_start, bounds, soft) == "с 3-й четверти"
    slow_then_great = with_quarters((0.56, 0.35), (0.56, 0.35), (0.63, 0.9), (0.64, 0.9))  # not dull enough to skip
    assert watch_hint(slow_then_great, bounds, soft) == "⤴ вторая половина интереснее"
    assert watch_hint(good_all_along, bounds, soft) is None
    fades = with_quarters((0.64, 0.9), (0.63, 0.9), (0.56, 0.35), (0.56, 0.35))
    assert watch_hint(fades, bounds, soft) is None  # a better first half is never hinted


def test_explain_adds_up_to_the_score():
    from nbahot.scoring.scorer import explain

    f = compute_features(reference("401772989"))
    rating = rate(f, CONFIG)
    assert rating.score < 100  # not capped, so the parts must add up exactly
    assert sum(explain(f, CONFIG).values()) == pytest.approx(rating.score)


def test_breakdown_is_collapsed_and_every_game_under_its_own_spoiler():
    start = entry("UTAH", "LAL", 1, 3, score="110 : 112")
    explained = DigestEntry(start.game, start.rating, start.final_score, watch_hint="с 3-й четверти",
                            breakdown="71 = концовка 24 · ход игры 30 · четверти 2/2/8/9")
    other = DigestEntry(entry("BOS", "NY", 2, 2).game, entry("BOS", "NY", 2, 2).rating, breakdown="30 = концовка 10")
    text = format_digest(date(2026, 10, 26), [explained, other], thresholds=[12, 40.3, 67.9, 87.8])
    assert "с 3-й четверти" in text
    block = text[text.index("<blockquote expandable>"):]
    assert block.endswith("</blockquote>") and "пороги: 🔥 12 · 🔥🔥 40 · 🔥🔥🔥 68 · 🚀 88" in block
    assert block.count("<tg-spoiler>") == 2
    assert "концовка 24" in re.search(r"<tg-spoiler>(.*?)</tg-spoiler>", block).group(1)
    assert "<blockquote" not in format_digest(date(2026, 10, 26), [explained])  # off without thresholds
