"""Rate a night of games and print the digest preview, spoiler-free.

    python scripts/rate_night.py                    # last US night
    python scripts/rate_night.py --date 2026-10-24
    python scripts/rate_night.py --fixtures tests/fixtures   # offline, from saved summaries
    python scripts/rate_night.py --debug            # numeric scores: SPOILERS

Without --show-scores the final scores in the spoiler blocks are replaced by a placeholder.
"""

from __future__ import annotations

import argparse
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from nbahot.data.espn import EspnProvider, parse_summary
from nbahot.digest import DigestEntry, format_digest
from nbahot.pipeline import ET, collect_entries, load_favorites, night_to_report, rate_game
from nbahot.scoring.scorer import load_config
from nbahot.scoring.stars import load_stars

PENDING = "⏳ ещё не закончен"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", type=date.fromisoformat, help="US (Eastern) game date, default: last night")
    parser.add_argument("--fixtures", help="directory with saved ESPN summaries instead of the network")
    parser.add_argument("--show-scores", action="store_true", help="print real scores in the spoiler blocks")
    parser.add_argument("--debug", action="store_true", help="print numeric scores (spoilers!)")
    args = parser.parse_args()

    config, favorites, stars = load_config(), load_favorites(), load_stars()
    if args.fixtures:
        files = sorted(Path(args.fixtures).glob("espn_summary_*.json"))
        details = [parse_summary(json.loads(f.read_text(encoding="utf-8"))) for f in files]
        entries = [rate_game(d, config, favorites, stars) if d.game.is_final and d.plays else DigestEntry(d.game, note=PENDING)
                   for d in details]
        night = min((d.game.start_utc for d in details), default=datetime.now(timezone.utc)).astimezone(ET).date()
    else:
        night = args.date or night_to_report(datetime.now(timezone.utc))
        entries = collect_entries(EspnProvider(), night, config, favorites, stars, PENDING)

    if args.debug:
        for e in entries:
            if e.rating:
                print(f"{e.game.id} {e.game.away}@{e.game.home}: personal score {e.rating.score:.1f} tier {e.rating.tier}")

    text = format_digest(night + timedelta(days=1), entries)
    if not args.show_scores:
        text = re.sub(r"<tg-spoiler>.*?</tg-spoiler>", "<tg-spoiler>[скрыто]</tg-spoiler>", text)
    print(text)


if __name__ == "__main__":
    main()
