"""A grid of terminal cells the views draw into, and that the terminal then shows: each cell a
character and a style name (see theme.py). Drawing is pure, so a screen can be tested as text.

Only printable text reaches a cell: control and format characters (escape codes, bidi marks)
are dropped here, whatever the caller passed, so nothing a message says can move the cursor,
recolour or retitle the terminal. A wide character takes two cells; a combining mark joins the
cell before it.
"""

from __future__ import annotations

import unicodedata

HIDDEN = ("Cc", "Cf", "Co", "Cs", "Cn", "Zl", "Zp")
JOINING = ("Mn", "Me")
ELLIPSIS = "…"


def char_width(char) -> int:
    category = unicodedata.category(char)
    if category in HIDDEN:
        return -1
    if category in JOINING:
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def width(text) -> int:
    """How many cells text takes on screen."""
    return sum(max(0, char_width(char)) for char in text)


def cut(text, room) -> str:
    """text cut to at most room cells."""
    out, used = [], 0
    for char in text:
        w = max(0, char_width(char))
        if used + w > room:
            break
        out.append(char)
        used += w
    return "".join(out)


def tail(text, room) -> str:
    """The end of text, as much as fits in room cells."""
    start, used = len(text), 0
    while start:
        used += max(0, char_width(text[start - 1]))
        if used > room:
            break
        start -= 1
    return text[start:]


def wrap(text, room) -> list:
    """text wrapped at spaces into lines of at most room cells; a word longer than a line is
    broken. Always at least one line."""
    room = max(1, room)
    lines, line, used = [], "", 0
    for word in text.split(" "):
        wide = width(word)
        grown = used + 1 + wide if line else wide
        if grown <= room:
            line, used = line + " " + word if line else word, grown
            continue
        if line:
            lines.append(line)
        while wide > room:
            head = cut(word, room)
            lines.append(head)
            word = word[len(head):]
            wide -= width(head)
        line, used = word, wide
    lines.append(line)
    return lines


def shorten(text, room, most=1) -> list:
    """text wrapped into at most `most` lines of room cells, the last ending in "…" when cut."""
    lines = wrap(text, room)
    if len(lines) <= most:
        return lines
    kept = lines[:most]
    last = kept[-1]
    while last and width(last + " " + ELLIPSIS) > room:
        last = last.rsplit(" ", 1)[0] if " " in last else cut(last, room - 2)
    kept[-1] = (last + " " + ELLIPSIS) if last else ELLIPSIS
    return kept


class Canvas:
    def __init__(self, cols, rows, style="base"):
        self.w = cols
        self.h = rows
        self.cells = [[[" ", style] for _ in range(cols)] for _ in range(rows)]

    def put(self, x, y, text, style="base", limit=None) -> int:
        """Write text from column x on row y, no further than column limit (default: the edge).
        Returns the column after it."""
        end = self.w if limit is None else min(limit, self.w)
        if not 0 <= y < self.h:
            return x + width(text)
        for char in str(text):
            w = char_width(char)
            if w < 0:
                continue
            if w == 0:
                if 0 < x <= end and x - 1 < self.w:
                    self.cells[y][x - 1][0] += char
                continue
            if x + w > end:
                return end
            if x >= 0:
                self.cells[y][x] = [char, style]
                if w == 2:
                    self.cells[y][x + 1] = ["", style]
            x += w
        return x

    def runs(self, x, y, parts, limit=None) -> int:
        for text, style in parts:
            x = self.put(x, y, text, style, limit)
        return x

    def right(self, x_end, y, parts) -> int:
        """Write parts so they end just before column x_end."""
        return self.runs(x_end - sum(width(text) for text, _ in parts), y, parts)

    def fill(self, x, y, w, h, style) -> None:
        for row in range(max(0, y), min(self.h, y + h)):
            for col in range(max(0, x), min(self.w, x + w)):
                self.cells[row][col] = [" ", style]

    def box(self, x, y, w, h, style, title=None, title_style=None) -> None:
        """A rounded frame, with an optional title in its top edge."""
        if w < 2 or h < 2:
            return
        self.put(x, y, "╭" + "─" * (w - 2) + "╮", style)
        for row in range(y + 1, y + h - 1):
            self.put(x, row, "│", style)
            self.put(x + w - 1, row, "│", style)
        self.put(x, y + h - 1, "╰" + "─" * (w - 2) + "╯", style)
        if title:
            self.put(x + 2, y, " %s " % cut(title, w - 6), title_style or style, limit=x + w - 2)

    def text(self) -> str:
        """The screen as plain text, without trailing spaces: what a snapshot test reads."""
        return "\n".join("".join(cell[0] for cell in row).rstrip() for row in self.cells)
