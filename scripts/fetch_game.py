"""Stage 0: download game data from ESPN without printing any spoilers.

    python scripts/fetch_game.py                    # games of the last US night
    python scripts/fetch_game.py --date 2026-10-24
    python scripts/fetch_game.py --game 401909860 --save
    python scripts/fetch_game.py --date 2026-10-24 --save   # save every game of that night

Scores, margins and overtime counts are never printed.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timezone
from pathlib import Path

from nbahot.data.base import GameDetail
from nbahot.data.espn import EspnProvider, parse_summary
from nbahot.pipeline import MSK, load_favorites, night_to_report

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "tests" / "fixtures"


def describe(detail: GameDetail, favorites: dict) -> str:
    plays = len(detail.plays)
    with_wp = sum(p.home_win_prob is not None for p in detail.plays)
    played = sum(p.played for p in detail.players)
    lines = [
        f"  plays: {plays}, win probability on {with_wp} ({with_wp / plays:.0%})" if plays else "  plays: 0",
        f"  players: {len(detail.players)} in box score, {played} played",
    ]

    fav_teams = set(favorites.get("teams") or [])
    hit_teams = fav_teams & {detail.game.home, detail.game.away}
    if hit_teams:
        lines.append(f"  ⭐ team: {', '.join(sorted(hit_teams))}")
    for fav in favorites.get("players") or []:
        line = next((p for p in detail.players if p.id == str(fav.get("espn_id"))), None)
        if line is not None:
            lines.append(f"  ⭐ {fav['name']}: {'played' if line.played else 'did not play'}")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", type=date.fromisoformat, help="US (Eastern) game date, default: last night")
    parser.add_argument("--game", help="ESPN event id")
    parser.add_argument("--save", action="store_true", help=f"save raw summary JSON to {FIXTURES.relative_to(ROOT)}")
    args = parser.parse_args()

    provider = EspnProvider()
    favorites = load_favorites()

    if args.game:
        game_ids = [args.game]
    else:
        game_date = args.date or night_to_report(datetime.now(timezone.utc))
        games = provider.list_games(game_date)
        print(f"{game_date}: {len(games)} games")
        for g in games:
            start = g.start_utc.astimezone(MSK).strftime("%d.%m %H:%M МСК")
            print(f"  {g.id}  {start}  {g.away} @ {g.home}  {'final' if g.is_final else 'not finished'}")
        if not args.save:
            return
        game_ids = [g.id for g in games if g.is_final]

    for game_id in game_ids:
        raw = provider.fetch_summary_raw(game_id)
        detail = parse_summary(raw)
        print(f"\n{game_id}  {detail.game.away} @ {detail.game.home}  {'final' if detail.game.is_final else 'not finished'}")
        print(describe(detail, favorites))
        if args.save:
            FIXTURES.mkdir(parents=True, exist_ok=True)
            path = FIXTURES / f"espn_summary_{game_id}.json"
            path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
            print(f"  saved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
