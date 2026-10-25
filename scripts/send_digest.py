"""Send the nightly digest to Telegram.

    python scripts/send_digest.py --run morning          # 08:00 MSK: the whole night
    python scripts/send_digest.py --run late             # 10:00 MSK: games unfinished at 08:00, if any
    python scripts/send_digest.py --run morning --dry-run   # print instead of sending (scores hidden)

Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (environment or .env, see scripts/telegram_setup.py).
Optional VK_SERVICE_TOKEN adds links to recordings and highlights from vkvideo.ru/@got_ball.
Run times live in config/bot.yaml.
"""

from __future__ import annotations

import argparse
import os
import re
from datetime import date, datetime, time, timedelta, timezone

import yaml

from nbahot.data.espn import EspnProvider
from nbahot.digest import format_digest
from nbahot.pipeline import (MSK, ROOT, attach_videos, collect_entries, load_favorites, morning_cutoff,
                             night_to_report, select_late)
from nbahot.scoring.scorer import load_config
from nbahot.scoring.stars import load_stars
from nbahot.settings import load_env, require
from nbahot.telegram import TelegramClient
from nbahot.vk import VkClient, VkError

BOT_CONFIG = ROOT / "config" / "bot.yaml"


def parse_time(value: str) -> time:
    return datetime.strptime(value, "%H:%M").time()


def channel_videos() -> list:
    """Recordings and highlights from VK; the digest goes out without links if VK is unavailable."""
    token = os.environ.get("VK_SERVICE_TOKEN", "").strip()
    if not token:
        print("VK_SERVICE_TOKEN is not set, sending without video links")
        return []
    try:
        return VkClient(token).channel_videos()
    except VkError as exc:
        print(f"VK unavailable, sending without video links: {exc}")
        return []


def build_message(run: str, night: date, bot: dict) -> str | None:
    morning, late = parse_time(bot["morning_utc"]), parse_time(bot["late_utc"])
    late_msk = datetime.combine(night, late, tzinfo=timezone.utc).astimezone(MSK).strftime("%H:%M")
    pending = f"⏳ оценка в {late_msk}" if run == "morning" else "⏳ ещё не закончен"

    entries = collect_entries(EspnProvider(), night, load_config(), load_favorites(), load_stars(), pending)
    entries = attach_videos(entries, channel_videos())
    night_of = night + timedelta(days=1)  # Moscow date the games were played into
    if run == "morning":
        return format_digest(night_of, entries)
    late_entries = select_late(entries, morning_cutoff(night, morning))
    return format_digest(night_of, late_entries, title_suffix=" · дополнение") if late_entries else None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--run", choices=["morning", "late"], required=True)
    parser.add_argument("--date", type=date.fromisoformat, help="US (Eastern) game date, default: last night")
    parser.add_argument("--dry-run", action="store_true", help="print the message instead of sending it")
    args = parser.parse_args()

    load_env()
    bot = yaml.safe_load(BOT_CONFIG.read_text(encoding="utf-8"))
    night = args.date or night_to_report(datetime.now(timezone.utc))
    message = build_message(args.run, night, bot)

    if message is None:
        print(f"{args.run}: nothing to send for {night}")
        return
    if args.dry_run:
        print(re.sub(r"<tg-spoiler>.*?</tg-spoiler>", "<tg-spoiler>[скрыто]</tg-spoiler>", message))
        return

    TelegramClient(require("TELEGRAM_BOT_TOKEN")).send_message(require("TELEGRAM_CHAT_ID"), message)
    print(f"{args.run}: digest for {night} sent")


if __name__ == "__main__":
    main()
