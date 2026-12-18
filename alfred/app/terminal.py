"""curses, from Python's standard library: draws the app's Canvas, reads keys, clicks and the
mouse wheel, and follows the pane's size on every resize. Colours are xterm-256 indices; on a
terminal with fewer, each is drawn as the nearest of the eight basic ones."""

from __future__ import annotations

import collections
import curses
import fcntl
import os
import struct
import sys
import termios

from alfred.app import theme

TICK_MS = 250
BURST_MS = 25  # one key's or one paste's characters arrive closer together than this
KEYS = {curses.KEY_UP: "up", curses.KEY_DOWN: "down", curses.KEY_LEFT: "left",
        curses.KEY_RIGHT: "right", curses.KEY_PPAGE: "pgup", curses.KEY_NPAGE: "pgdn", curses.KEY_END: "end",
        curses.KEY_ENTER: "enter", curses.KEY_BACKSPACE: "backspace", curses.KEY_DC: "backspace",
        curses.KEY_RESIZE: "resize"}
# End, as terminals and multiplexers send it after ESC; curses names only its terminfo's own.
END_SEQUENCES = ("[4~", "[8~", "[F", "OF")
CHARACTERS = {"\n": "enter", "\r": "enter", "\x1b": "esc", "\x7f": "backspace", "\b": "backspace",
              " ": "space", "\x15": "clear", "\t": "tab"}
# The first mouse protocol of ncurses, the one macOS ships, has no fifth button: it reports the
# wheel turned down as a mouse position.
WHEEL_DOWN = getattr(curses, "BUTTON5_PRESSED", curses.REPORT_MOUSE_POSITION)
MOUSE = curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED | curses.BUTTON4_PRESSED | WHEEL_DOWN
BASIC = [(0, 0, 0), (205, 0, 0), (0, 205, 0), (205, 205, 0), (0, 0, 238), (205, 0, 205),
         (0, 205, 205), (229, 229, 229)]


Click = collections.namedtuple("Click", "x y")


def mouse_event(x, y, buttons):
    """A mouse event as the app takes it: "wheelup", "wheeldown", a Click, or None."""
    if buttons & curses.BUTTON4_PRESSED:
        return "wheelup"
    if buttons & WHEEL_DOWN:
        return "wheeldown"
    if buttons & (curses.BUTTON1_PRESSED | curses.BUTTON1_CLICKED):
        return Click(x, y)
    return None


def key_name(raw):
    """A key as the app names it: "up", "enter", "esc", a character, or None."""
    if isinstance(raw, int):
        return KEYS.get(raw)
    if raw in CHARACTERS:
        return CHARACTERS[raw]
    return raw if raw.isprintable() else None


class Keys:
    """The person's keys, one at a time. A terminal sends some keys as several characters, and a
    paste as many at once."""

    def __init__(self, screen):
        self.screen = screen
        self.ahead = None

    def _get(self, wait_ms):
        raw, self.ahead = self.ahead, None
        if raw is None:
            self.screen.timeout(wait_ms)
            try:
                raw = self.screen.get_wch()
            except curses.error:
                pass  # no key within the wait
        return raw

    def next(self, typing):
        """The next key's name or Click, or None: no key within the tick, or one the app does not
        use. Only an ESC by itself is "esc"; ESC and the characters of End are "end", and any
        other key sent as several characters is dropped. A character with more text right
        behind it is pasted: in a text box it is text, a line break a space, and anywhere else
        the whole paste is dropped."""
        raw = self._get(TICK_MS)
        if raw == curses.KEY_MOUSE:
            try:
                _, x, y, _, buttons = curses.getmouse()
            except curses.error:
                return None  # an event curses could not read
            return mouse_event(x, y, buttons)
        if not isinstance(raw, str):
            return KEYS.get(raw)
        name = key_name(raw)
        if typing and name not in ("esc", "enter"):
            return name
        self.ahead = self._get(BURST_MS)
        pasted = isinstance(self.ahead, str)
        if typing and name == "enter":
            return "space" if pasted else name
        if pasted or (name == "esc" and self.ahead is not None):
            burst = []
            while True:
                raw = self._get(BURST_MS)
                if raw is None:
                    break
                burst.append(raw)
            text = "".join(raw for raw in burst if isinstance(raw, str))
            return "end" if name == "esc" and len(text) == len(burst) and text in END_SEQUENCES else None
        return name

    def text_waiting(self) -> bool:
        """Whether the next key has already arrived and is plain text."""
        if self.ahead is None:
            self.ahead = self._get(0)
        return isinstance(self.ahead, str) and self.ahead.isprintable()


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
    curses.mousemask(MOUSE)
    curses.mouseinterval(0)  # a press acts at once, without waiting to see whether it is a click
    if curses.has_colors():
        curses.start_color()
        curses.use_default_colors()
    palette = Palette(theme.styles(base_bg), base_bg)
    keys = Keys(screen)
    while True:
        app.pump()
        rows, cols = screen.getmaxyx()
        app.aspect = cell_aspect() or app.aspect
        paint(screen, app.render(cols, rows), palette)
        typing = app.typing()
        name = keys.next(typing)
        if isinstance(name, Click):
            app.click(name.x, name.y)
            continue
        while typing and name and (len(name) == 1 or name == "space") and keys.text_waiting():
            app.key(name)
            name = keys.next(typing)
        if name is not None and not app.key(name):
            return
