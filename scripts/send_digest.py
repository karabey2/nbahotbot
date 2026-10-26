"""Send or update the nightly digest in Telegram.

    python scripts/send_digest.py               # send tonight's digest, or update the pinned one
    python scripts/send_digest.py --dry-run     # print instead of sending (scores hidden)
    python scripts/send_digest.py --force-new   # send a new message even if tonight's is pinned

Safe to run many times: the first run sends and pins the digest, later runs only fill in games
that were still unrated ("⏳") by editing the pinned message. The schedule lives in
.github/workflows/digest.yml.

Needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID (environment or .env, see scripts/telegram_setup.py).
Optional VK_SERVICE_TOKEN adds links to recordings and highlights from vkvideo.ru/@got_ball.
"""

from __future__ import annotations

import argparse
import os
import re
from datetime import date, datetime, timedelta, timezone

from nbahot.data.espn import EspnProvider
from nbahot.delivery import decide, is_loud, plain_text
from nbahot.digest import format_digest, night_title
from nbahot.pipeline import attach_videos, collect_entries, load_digest_settings, load_favorites, night_to_report
from nbahot.scoring.scorer import load_config
from nbahot.scoring.stars import load_stars
from nbahot.settings import load_env, require
from nbahot.telegram import TelegramClient, TelegramError
from nbahot.vk import VkClient, VkError

PENDING_NOTE = "⏳ оценка появится здесь позже"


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--date", type=date.fromisoformat, help="US (Eastern) game date, default: last night")
    parser.add_argument("--dry-run", action="store_true", help="print the message instead of sending it")
    parser.add_argument("--force-new", action="store_true", help="send a new message even if one is pinned")
    args = parser.parse_args()

    load_env()
    night = args.date or night_to_report(datetime.now(timezone.utc))
    night_of = night + timedelta(days=1)  # Moscow date the games were played into
    config = load_config()
    entries = collect_entries(EspnProvider(), night, config, load_favorites(), load_stars(), PENDING_NOTE)
    if not entries:
        print(f"no games on {night}, nothing to send")
        return
    if all(e.note == PENDING_NOTE for e in entries):  # e.g. a manual run in the evening, before tip-off
        print(f"no game of {night} has finished yet, nothing to send")
        return
    thresholds = config["tiers"] if load_digest_settings()["show_breakdown"] else None
    message = format_digest(night_of, attach_videos(entries, channel_videos()), thresholds=thresholds)

    if args.dry_run:
        print(re.sub(r"<tg-spoiler>.*?</tg-spoiler>", "<tg-spoiler>[скрыто]</tg-spoiler>", message))
        return

    client, chat_id = TelegramClient(require("TELEGRAM_BOT_TOKEN")), require("TELEGRAM_CHAT_ID")
    pinned = client.get_chat(chat_id).get("pinned_message") or {}
    action = "send" if args.force_new else decide(pinned.get("text"), night_title(night_of), plain_text(message))

    if action == "send":
        sent = client.send_message(chat_id, message, silent=not is_loud(entries))
        if pinned.get("message_id"):
            try:
                client.unpin_message(chat_id, pinned["message_id"])
            except TelegramError as exc:  # e.g. the old digest was deleted by hand
                print(f"could not unpin the previous digest: {exc}")
        client.pin_message(chat_id, sent["message_id"])
        print(f"digest for {night} sent and pinned")
    elif action == "update":
        client.edit_message(chat_id, pinned["message_id"], message)
        print(f"digest for {night} updated")
    else:
        print(f"digest for {night} is already up to date")


if __name__ == "__main__":
    main()
