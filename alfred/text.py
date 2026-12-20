"""Text rules shared by the list, the screen and sending.

Text written by other people must not be able to move the cursor, change colours or retitle
the terminal, so everything shown is cleaned first. A draft is stored already in the form the
screen shows, so the text the person approves is exactly the text that is sent.
"""

from __future__ import annotations

import re
import unicodedata

HIDDEN = ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp")
QUESTION = re.compile(r"\[[^\]\n]*\?\]")


def clean(text, limit=None) -> str:
    text = "" if text is None else str(text)
    out = []
    for char in text:
        if char in "\n\r\t\u2028\u2029":
            out.append(" ")
        elif unicodedata.category(char) in HIDDEN:
            continue
        else:
            out.append(char)
    text = " ".join("".join(out).split())
    if limit is not None and len(text) > limit:
        text = text[: max(0, limit - 3)] + "..."
    return text


def trim(value, limit) -> str:
    """value as text, cut to limit characters with "..." when longer: long text from a check is
    trimmed, never rejected."""
    value = "" if value is None else str(value)
    return value if len(value) <= limit else value[: limit - 3] + "..."


def clean_block(text) -> str:
    """Like clean, but keeps line breaks (for showing a draft)."""
    lines = [clean(line) for line in ("" if text is None else str(text)).splitlines()]
    return "\n".join(lines)


def draft_text(text) -> str:
    """A draft as the screen shows it: no hidden characters, single spaces, no outer blank lines."""
    return clean_block(text).strip("\n")


def has_open_question(text) -> bool:
    return bool(QUESTION.search(text or ""))
