"""One-time Telegram setup: find your chat id and send a test message.

1. Create a bot with @BotFather (/newbot) and put its token into .env:
       TELEGRAM_BOT_TOKEN=123456:ABC...
2. Open the bot in Telegram and press Start (or send any message).
3. Run:  python scripts/telegram_setup.py

The chat id is saved to .env as TELEGRAM_CHAT_ID.
"""

from __future__ import annotations

from nbahot.settings import load_env, require, save_env_value
from nbahot.telegram import TelegramClient


def main() -> None:
    load_env()
    client = TelegramClient(require("TELEGRAM_BOT_TOKEN"))
    bot = client.get_me()
    print(f"bot: @{bot['username']}")

    chats = {}
    for update in client.get_updates():
        message = update.get("message") or update.get("edited_message") or {}
        chat = message.get("chat") or {}
        if chat.get("type") == "private":
            chats[chat["id"]] = chat.get("first_name") or chat.get("username") or ""
    if not chats:
        raise SystemExit(f"no messages yet: open @{bot['username']} in Telegram, press Start and run this again")
    if len(chats) > 1:
        print("several people wrote to the bot, using the latest one: " + ", ".join(chats.values()))

    chat_id, name = list(chats.items())[-1]
    save_env_value("TELEGRAM_CHAT_ID", str(chat_id))
    client.send_message(chat_id, "✅ <b>nbaHOT подключён.</b>\nСводка будет приходить в 08:00 МСК, без спойлеров.")
    print(f"chat of {name} saved to .env, test message sent")


if __name__ == "__main__":
    main()
