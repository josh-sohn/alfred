"""curses, from Python's standard library: draws the app's Canvas, reads keys, and follows the
pane's size on every resize. Colours are xterm-256 indices; on a terminal with fewer, each is
drawn as the nearest of the eight basic ones."""

from __future__ import annotations

import curses
import fcntl
import os
import struct
import sys
import termios

from alfred.app import theme

TICK_MS = 250
KEYS = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_LEFT: "left",
        curses.KEY_RIGHT: "right", curses.KEY_PPAGE: "pgup", curses.KEY_NPAGE: "pgdn",
        curses.KEY_ENTER: "enter", curses.KEY_BACKSPACE: "backspace", curses.KEY_DC: "backspace",
        curses.KEY_RESIZE: "resize"}
CHARACTERS = {"\n": "enter", "\r": "enter", "\x1b": "esc", "\x7f": "backspace", "\b": "backspace",
              " ": "space", "\x15": "clear", "\t": "tab"}
BASIC = [(0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238), (205, 0, 205),
         (0, 205, 205), (229, 229, 229)]


def key_name(raw):
    """A key as the app names it: "up", "enter", "esc", a character, or None."""
    if isinstance(raw, int):
        return KEYS.get(raw)
    if raw in CHARACTERS:
        return CHARACTERS[raw]
    return raw if raw.isprintable() else None


def rgb(index):
    if index < 232:
        index -= 16
        levels = [0, 95, 135, 175, 215, 255]
        return levels[index // 36], levels[(index // 6) % 6], levels[index % 6]
    grey = 8 + 10 * (index - 232)
    return grey, grey, grey


def nearest_basic(index) -> int:
    r, g, b = rgb(index)
    return min(range(8), key=lambda i: sum((a - c) ** 2 for a, c in zip((r, g, b), BASIC[i])))


class Palette:
    """Style name -> curses attribute, a colour pair made the first time a style is used."""

    def __init__(self, styles, base_bg):
        self.styles = styles
        self.base_bg = base_bg
        self.pairs = {}
        self.attrs = {}
        self.colours = curses.COLORS if curses.has_colors() else 0

    def colour(self, index):
        if index is None:
            return -1
        return index if self.colours >= 256 else nearest_basic(index)

    def attr(self, name):
        if name in self.attrs:
            return self.attrs[name]
        fg, bg, flags = theme.resolve(self.styles, name, self.base_bg)
        value = 0
        if self.colours:
            key = (self.colour(fg), self.colour(bg))
            if key not in self.pairs and len(self.pairs) + 1 < min(curses.COLOR_PAIRS, 256):
                curses.init_pair(len(self.pairs) + 1, *key)
                self.pairs[key] = len(self.pairs) + 1
            value |= curses.color_pair(self.pairs.get(key, 0))
        for flag in flags:
            value |= {"bold": curses.A_BOLD, "underline": curses.A_UNDERLINE}[flag]
        self.attrs[name] = value
        return value


def paint(screen, canvas, palette) -> None:
    for y, row in enumerate(canvas.cells):
        x = 0
        while x < len(row):
            style = row[x][1]
            run, end = [], x
            while end < len(row) and row[end][1] == style:
                run.append(row[end][0])
                end += 1
            try:
                screen.addstr(y, x, "".join(run), palette.attr(style))
            except curses.error:
                pass  # the bottom-right cell cannot be written without scrolling
            x = end
    screen.noutrefresh()
    curses.doupdate()


def cell_aspect(fd=None):
    """A cell's width over its height, from the size in pixels the terminal reports for its
    window, or None when it reports none."""
    try:
        fd = sys.stdout.fileno() if fd is None else fd
        rows, cols, x_pixels, y_pixels = struct.unpack(
            "HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, struct.pack("HHHH", 0, 0, 0, 0)))
    except (OSError, ValueError):
        return None
    if not (rows and cols and x_pixels and y_pixels):
        return None
    aspect = (x_pixels / float(cols)) / (y_pixels / float(rows))
    return aspect if 0.3 <= aspect <= 0.8 else None


def run(app, base_bg) -> None:
    """Run the app in the terminal until the person quits. Ctrl-C quits too."""
    os.environ.setdefault("ESCDELAY", "25")
    curses.wrapper(_loop, app, base_bg)


def _loop(screen, app, base_bg) -> None:
    curses.curs_set(0)
    screen.keypad(True)
    screen.timeout(TICK_MS)
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
    palette = Palette(theme.styles(base_bg), base_bg)
    while True:
        rows, cols = screen.getmaxyx()
        app.aspect = cell_aspect() or app.aspect
        paint(screen, app.render(cols, rows), palette)
        try:
            raw = screen.get_wch()
        except curses.error:
            raw = None  # no key within the tick
        app.pump()
        name = key_name(raw) if raw is not None else None
        if name is not None and not app.key(name):
            return
