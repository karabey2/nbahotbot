"""One digest message per night: sent once, pinned, then updated in place.

Scheduled runs on GitHub Actions can start late or twice, so the digest is sent by whichever
run comes first and every later run only looks at the pinned message: if it is tonight's and
some games were still unrated ("⏳", "❔"), the message is edited; otherwise nothing happens.
"""

from __future__ import annotations

import html
import re

from nbahot.digest import DigestEntry

UNFINISHED_MARKS = ("⏳", "❔")
LOUD_FROM_TIER = 4  # 🔥🔥🔥 and 🚀 ring; quieter nights arrive silently


def plain_text(message_html: str) -> str:
    """What Telegram stores as the message text: markup removed, entities decoded."""
    return html.unescape(re.sub(r"<[^>]+>", "", message_html))


def decide(pinned_text: str | None, title: str, new_text: str) -> str:
    """'send' a new digest, 'update' the pinned one, or 'skip'.

    `title` is the plain first line of tonight's digest, `new_text` the plain text of the digest
    as it would look now.
    """
    if not pinned_text or not pinned_text.startswith(title):
        return "send"
    if pinned_text == new_text or not any(mark in pinned_text for mark in UNFINISHED_MARKS):
        return "skip"
    return "update"


def is_loud(entries: list[DigestEntry]) -> bool:
    return any(e.is_favorite or (e.rating and e.rating.tier >= LOUD_FROM_TIER) for e in entries)
