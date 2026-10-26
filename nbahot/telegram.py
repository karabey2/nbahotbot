"""Minimal Telegram Bot API client.

The token is part of every request URL, so transport errors are re-raised without the URL:
nothing that reaches logs or tracebacks contains the token.
"""

from __future__ import annotations

import html
import re
import time
from typing import Any

import httpx

API_URL = "https://api.telegram.org/bot{token}/{method}"
MAX_MESSAGE_LENGTH = 4096


class TelegramError(RuntimeError):
    pass


def visible_length(text: str) -> int:
    """Length Telegram checks against the limit: text without markup, in UTF-16 code units."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text))
    return len(plain.encode("utf-16-le")) // 2


def check_length(text: str) -> None:
    length = visible_length(text)
    if length > MAX_MESSAGE_LENGTH:
        raise TelegramError(f"message is {length} characters, the limit is {MAX_MESSAGE_LENGTH}")


class TelegramClient:
    def __init__(self, token: str, client: httpx.Client | None = None, retries: int = 3) -> None:
        self._token = token
        self._client = client or httpx.Client(timeout=30)
        self._retries = retries

    def call(self, method: str, **params: Any) -> Any:
        url = API_URL.format(token=self._token, method=method)
        for attempt in range(1, self._retries + 1):
            try:
                response = self._client.post(url, json=params)
            except httpx.TransportError as exc:
                if attempt == self._retries:
                    raise TelegramError(f"{method}: network error ({type(exc).__name__})") from None
                time.sleep(2 * attempt)
                continue
            data = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
            if data.get("ok"):
                return data["result"]
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if (retry_after or response.status_code >= 500) and attempt < self._retries:
                time.sleep(retry_after or 2 * attempt)
                continue
            raise TelegramError(f"{method}: {response.status_code} {data.get('description', 'unexpected response')}")
        raise AssertionError("unreachable")

    def send_message(self, chat_id: str | int, text: str, silent: bool = False) -> dict:
        check_length(text)
        return self.call("sendMessage", chat_id=chat_id, text=text, parse_mode="HTML",
                         link_preview_options={"is_disabled": True}, disable_notification=silent)

    def edit_message(self, chat_id: str | int, message_id: int, text: str) -> dict:
        check_length(text)
        return self.call("editMessageText", chat_id=chat_id, message_id=message_id, text=text, parse_mode="HTML",
                         link_preview_options={"is_disabled": True})

    def get_chat(self, chat_id: str | int) -> dict:
        return self.call("getChat", chat_id=chat_id)

    def pin_message(self, chat_id: str | int, message_id: int) -> None:
        self.call("pinChatMessage", chat_id=chat_id, message_id=message_id, disable_notification=True)

    def unpin_message(self, chat_id: str | int, message_id: int) -> None:
        self.call("unpinChatMessage", chat_id=chat_id, message_id=message_id)

    def get_me(self) -> dict:
        return self.call("getMe")

    def get_updates(self) -> list[dict]:
        return self.call("getUpdates")
