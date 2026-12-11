"""The pictures: the bat signal over the checklist while anything is open, and Gotham's night
sky, with a crescent moon, when nothing is.

The signal and the moon are drawn in braille dots, 2 across and 4 down in each cell, so their
edges are fine; a cell whose dots are all lit is drawn solid. Their size comes from the shape of
the terminal's cells (`aspect`, a cell's width over its height), never from the pane's width, so
they keep their proportions on any screen; they come in whole sizes, and where the smallest does
not fit they are left out. They are drawn on blank cells only, so they pass behind text and
never cover it, and they are still: nothing moves or redraws on a timer. A dot's colour becomes
a style named "px:<foreground>:<background>", which theme.py resolves; "base" is the screen's
own background, so the bat shows the pane's colour, charcoal or herdr's.
"""

from __future__ import annotations

import random

LIGHT = 221  # the oval of light
BEAM = 238  # the searchlight's beam
MOON = 230
CELL_ASPECT = 0.5  # a cell's width over its height when the terminal does not say
DOT = 0x2800
DOT_BITS = ((0x01, 0x08), (0x02, 0x10), (0x04, 0x20), (0x40, 0x80))  # [row][column] in a cell
SOLID = ""
OVAL = 1.7  # the oval's width over its height, as seen on screen
SIGNAL_SIZES = (4, 3)  # rows tall, the largest first
SIGNAL_ROWS = (1, 4)  # beside the opening and count lines, above the table
CLEARANCE = 6  # cells between the text and the oval
BEAM_CELLS = 14  # how far left of the oval the beam starts
SAMPLES = 4  # samples a dot takes across and down, to decide if it is lit

# Batman's signal, as the person asked for it: the right half of the bat, in the oval's own
# coordinates (x from 0 at the middle to 1 at the right edge, y from -1 at the top to 1 at the
# bottom), clockwise from the top of the head; the left half mirrors it.
BAT_HALF = (
    (0.00, -0.26), (0.05, -0.28), (0.09, -0.62), (0.15, -0.26), (0.21, -0.14),
    (0.40, -0.18), (0.56, -0.28), (0.68, -0.42), (0.74, -0.66), (0.86, -0.40),
    (0.94, -0.10), (0.92, 0.14), (0.80, 0.00), (0.68, 0.06), (0.60, 0.34),
    (0.50, 0.12), (0.40, 0.14), (0.32, 0.44), (0.22, 0.24), (0.12, 0.28),
    (0.05, 0.40), (0.00, 0.64))
BAT = BAT_HALF + tuple((-x, y) for x, y in reversed(BAT_HALF[1:-1]))


def inside(polygon, x, y) -> bool:
    """Whether (x, y) is inside the polygon, by counting edge crossings."""
    hit = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def shape(rows_tall, ratio, aspect, lit, colour) -> dict:
    """{(x, y): colour} for the dots of a shape rows_tall cells high and ratio times as wide as
    high on screen, lit where lit(x, y) holds for most of the dot, x and y running from -1 to 1
    across the shape. A dot is half a cell wide and a quarter of one high."""
    height = rows_tall * 4
    width = max(2, int(round(rows_tall * 4 * ratio / (2 * aspect))))
    dots = {}
    for x in range(width):
        for y in range(height):
            hits = sum(1 for i in range(SAMPLES) for j in range(SAMPLES)
                       if lit(2.0 * (x + (i + 0.5) / SAMPLES) / width - 1,
                              2.0 * (y + (j + 0.5) / SAMPLES) / height - 1))
            if hits * 2 >= SAMPLES * SAMPLES:
                dots[(x, y)] = colour
    return dots


def emblem(rows_tall, aspect=CELL_ASPECT) -> dict:
    """The signal's dots: the oval of light, with the bat left dark in it."""
    return shape(rows_tall, OVAL, aspect, lambda x, y: x * x + y * y <= 1 and not inside(BAT, x, y), LIGHT)


def crescent(rows_tall, aspect=CELL_ASPECT) -> dict:
    """The moon's dots: a full disc less a second one over its upper right."""
    return shape(rows_tall, 1.0, aspect,
                 lambda x, y: x * x + y * y <= 1 and (x - 0.48) ** 2 + (y + 0.22) ** 2 > 0.78 ** 2, MOON)


def pixel_style(fg, bg=None) -> str:
    return "px:%s:%s" % (fg, bg if bg is not None else "base")


def blank(canvas, x, y) -> bool:
    return canvas.cells[y][x] == [" ", "base"]


def plot(canvas, dots, left, top, rank=(LIGHT, MOON, BEAM)) -> None:
    """Draw {(x, y): colour} in dots from cell (left, top), on blank cells only. A cell takes
    one colour, the first of rank among its dots; a cell whose dots are all lit is solid."""
    cells = {}
    for (x, y), colour in dots.items():
        cells.setdefault((left + x // 2, top + y // 4), {})[(x % 2, y % 4)] = colour
    for (cx, cy), found in cells.items():
        if not (0 <= cx < canvas.w and 0 <= cy < canvas.h) or not blank(canvas, cx, cy):
            continue
        colour = next(c for c in rank if c in found.values())
        mine = [spot for spot, c in found.items() if c == colour]
        if len(mine) == 8 and SOLID:
            canvas.put(cx, cy, SOLID, pixel_style(colour))
        else:
            canvas.put(cx, cy, chr(DOT + sum(DOT_BITS[row][column] for column, row in mine)),
                       pixel_style(colour))


def signal_width(rows_tall, aspect=CELL_ASPECT) -> int:
    """How many cells wide the oval is."""
    return (int(round(rows_tall * 4 * OVAL / (2 * aspect))) + 1) // 2


def signal_fits(width, text_widths, aspect=CELL_ASPECT):
    """The rows tall of the largest signal that fits beside lines of these widths (counted
    from column 0) on rows 1 to 4 of a screen this wide, or None when none leaves the text its
    room."""
    for rows_tall in SIGNAL_SIZES:
        if width - 3 - signal_width(rows_tall, aspect) > max(text_widths[:rows_tall] or [0]) + CLEARANCE:
            return rows_tall
    return None


def bat_signal(canvas, aspect=CELL_ASPECT) -> bool:
    """The signal in the blank top right of the checklist: the oval of light with the bat in
    it, at the end of a beam rising from the left. False when it does not fit beside the text."""
    first, last = SIGNAL_ROWS
    ends = [text_end(canvas, y) + 1 for y in range(first, last + 1)]
    rows_tall = signal_fits(canvas.w, ends, aspect)
    if rows_tall is None:
        return False
    oval = emblem(rows_tall, aspect)
    width = max(x for x, _ in oval) + 1
    left = canvas.w - 3 - signal_width(rows_tall, aspect)
    dots = {(x + BEAM_CELLS * 2, y): c
            for (x, y), c in beam(width, rows_tall * 4, (last - first + 1) * 4)}
    dots.update({(x + BEAM_CELLS * 2, y): c for (x, y), c in oval.items()})
    plot(canvas, dots, left - BEAM_CELLS, first)
    return True


def beam(width, height, floor):
    """The beam's dots, in the oval's coordinates: a wedge from low on the left, BEAM_CELLS
    cells away, widening to the oval's middle, every other dot lit so it reads as haze."""
    start_x, start_y = -BEAM_CELLS * 2, floor - 1.0
    end_x, end_y = width * 0.4, height / 2.0
    for x in range(int(start_x), int(end_x) + 1):
        t = (x - start_x) / (end_x - start_x)
        centre = start_y + (end_y - start_y) * t
        half = 0.6 + height * 0.42 * t
        for y in range(floor):
            if abs(y + 0.5 - centre) <= half and (x + y) % 2 == 0:
                yield (x, y), BEAM


def text_end(canvas, y) -> int:
    """The last column with anything drawn on row y, or -1."""
    for x in range(canvas.w - 1, -1, -1):
        if not blank(canvas, x, y):
            return x
    return -1


MOON_ROWS = 4
STAR_TONES = ("star0", "star1", "star2", "star3")


def moon(canvas, top_y, aspect=CELL_ASPECT) -> None:
    """The crescent, high in the sky to the right, with clear sky around it."""
    dots = crescent(MOON_ROWS, aspect)
    cells = (max(x for x, _ in dots) + 2) // 2
    left = int(canvas.w * 0.78) - cells // 2
    canvas.fill(left - 2, top_y, cells + 4, MOON_ROWS + 2, "base")
    plot(canvas, dots, left, top_y + 1)


def city(canvas, top_y, base_y, seed=11, aspect=CELL_ASPECT) -> None:
    """Gotham at night, filling rows top_y to base_y: stars, denser near the top, and the moon;
    a far row of tall towers with a rare window and antenna; a near row of lower buildings with
    a grid of windows, a few lit. Heights scale with the rows given, so a taller pane gets a
    taller city and more sky. A fixed seed keeps it the same on every redraw."""
    rnd = random.Random(seed)
    span = base_y - top_y + 1
    if span < 3:
        return
    for _ in range(int(canvas.w * span / 9)):
        y = top_y + int(rnd.random() ** 1.6 * span * 0.8)
        x = rnd.randrange(1, canvas.w - 1)
        r = rnd.random()
        glyph, tone = ("·", 0) if r < 0.55 else ("·", 1) if r < 0.8 else ("·", 2) if r < 0.93 else \
            ("•", 1) if r < 0.985 else ("+", 3)
        canvas.put(x, y, glyph, STAR_TONES[tone])
    if span >= MOON_ROWS + 8:
        moon(canvas, top_y, aspect)
    x = 0
    while x < canvas.w:  # the far row
        wide = rnd.choice([4, 5, 6, 7, 8, 9])
        tall = max(3, int(span * rnd.uniform(0.28, 0.62)))
        for yy in range(base_y - tall + 1, base_y + 1):
            canvas.put(x, yy, "█" * min(wide, canvas.w - x), "far")
        if rnd.random() < 0.45:
            canvas.put(x, base_y - tall, "▄" * min(wide, canvas.w - x), "far")
        if rnd.random() < 0.25 and wide >= 5:
            canvas.put(x + wide // 2, base_y - tall - (1 if rnd.random() < 0.5 else 0), "╻", "far")
        for _ in range(rnd.randrange(0, 3)):
            wx, wy = x + rnd.randrange(1, max(2, wide - 1)), base_y - rnd.randrange(2, tall)
            if wx < canvas.w:
                canvas.put(wx, wy, "▪", "lit_far")
        x += wide + rnd.choice([0, 0, 1])
    x = rnd.randrange(0, 3)
    while x < canvas.w:  # the near row, in front
        wide = rnd.choice([5, 6, 7, 8, 9, 11])
        tall = max(2, int(span * rnd.uniform(0.14, 0.36)))
        style = rnd.choice(["near", "near2"])
        for yy in range(base_y - tall + 1, base_y + 1):
            canvas.put(x, yy, "█" * min(wide, canvas.w - x), style)
        if rnd.random() < 0.5:  # a half-row roof, over the sky or over a far tower behind it
            for rx in range(x, min(x + wide, canvas.w)):
                behind = canvas.cells[base_y - tall][rx][1] in ("far", "lit_far")
                canvas.put(rx, base_y - tall, "▄", style + ("_on_far" if behind else ""))
        for wy in range(base_y - tall + 2, base_y, 2):
            for wx in range(x + 1, min(x + wide - 1, canvas.w), 2):
                if rnd.random() < 0.16:
                    lit = ("lit" if rnd.random() < 0.3 else "lit2") if style == "near" else "lit_n2"
                    canvas.put(wx, wy, "▪", lit)
        x += wide + rnd.choice([1, 2, 3, 4])
