"""Check that a server can reach everything the bot needs. Run it before renting for long:

    python scripts/check_server.py

Needs TELEGRAM_BOT_TOKEN and VK_SERVICE_TOKEN in .env (or the environment). Prints only OK / FAIL
and response times, never the tokens.
"""

from __future__ import annotations

import os
import time
from datetime import date

import httpx

from nbahot.data.espn import EspnProvider
from nbahot.settings import load_env
from nbahot.telegram import TelegramClient
from nbahot.vk import CHANNEL_ID, VkClient


def check(name: str, action) -> bool:
    started = time.monotonic()
    try:
        detail = action()
    except Exception as exc:  # report every failure, keep checking the rest
        print(f"FAIL  {name:10} {type(exc).__name__}: {str(exc)[:120]}")
        return False
    print(f"OK    {name:10} {time.monotonic() - started:5.1f} s  {detail}")
    return True


def main() -> None:
    load_env()
    telegram_token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    vk_token = os.environ.get("VK_SERVICE_TOKEN", "").strip()

    results = [
        check("Telegram", lambda: "@" + TelegramClient(telegram_token, retries=1).get_me()["username"])
        if telegram_token else print("SKIP  Telegram   TELEGRAM_BOT_TOKEN is not set"),
        check("ESPN", lambda: f"{len(EspnProvider(retries=1).list_games(date.today()))} games today"),
        check("VK", lambda: VkClient(vk_token).call("groups.getById", group_id=CHANNEL_ID)["groups"][0]["name"])
        if vk_token else print("SKIP  VK         VK_SERVICE_TOKEN is not set"),
        check("vkvideo", lambda: f"HTTP {httpx.get('https://vkvideo.ru', timeout=20).status_code}"),
    ]
    print("\nall good" if all(r is not False for r in results) else "\nsomething is unreachable, see FAIL above")


if __name__ == "__main__":
    main()
