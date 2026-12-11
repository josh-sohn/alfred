"""The pictures: the bat signal over the checklist while anything is open, and Gotham's night
sky, with a crescent moon, when nothing is.

The signal and the moon are solid: each cell is split into a grid of pixels, 2 across and 3
down (the sextant block characters, U+1FB00 on), or 2 by 2 (the quadrant blocks) where the
terminal is known not to draw sextants, and takes two colours. Terminals that draw block
characters themselves, as WezTerm, kitty and Ghostty do, fill each pixel edge to edge, so
nothing shows between them. Their size comes from the pane's height and the shape of the
terminal's cells (`aspect`, a cell's width over its height), never from the pane's width, so
they keep their proportions on any screen; they come in whole rows, a smaller one where a
larger does not fit, and none where the smallest does not. They are drawn on blank cells
only, so they pass behind text and never cover it, and they are still: nothing moves or
redraws on a timer. A pixel's colour becomes a style named "px:<foreground>:<background>",
which theme.py resolves; "base" is the screen's own background, so the bat shows the pane's
colour, charcoal or herdr's.
"""

from __future__ import annotations

import random

LIGHT = 221  # the oval of light
BEAM, BEAM_CORE = 235, 236  # the searchlight's beam, brighter near the oval
MOON = 230
RANK = (LIGHT, MOON, BEAM_CORE, BEAM)  # which colour a cell keeps first
CELL_ASPECT = 0.5  # a cell's width over its height when the terminal does not say
SEXTANTS, QUADRANTS = (2, 3), (2, 2)  # pixels across and down a cell
QUADRANT_GLYPHS = {1: "▘", 2: "▝", 3: "▀", 4: "▖", 5: "▌", 6: "▞", 7: "▛", 8: "▗", 9: "▚",
                   10: "▐", 11: "▜", 12: "▄", 13: "▙", 14: "▟", 15: "█"}
OVAL = 1.7  # the oval's width over its height, as seen on screen
SIGNAL_MOST, SIGNAL_LEAST = 7, 3  # rows tall
LIST_ROWS = 15  # the rows the checklist keeps below a signal taller than 4 rows
CLEARANCE = 6  # cells between the text and the oval
SAMPLES = 4  # samples a pixel takes across and down, to decide its colour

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


def grid_for(env) -> tuple:
    """The pixel grid to draw with: sextants, except in Apple's Terminal, which has no glyphs
    for them and gets quadrants."""
    return QUADRANTS if env.get("TERM_PROGRAM") == "Apple_Terminal" else SEXTANTS


def glyph(mask, grid) -> str:
    """The block character whose pixels, row by row from the top left, are lit as in mask."""
    n = sum(1 << i for i, lit in enumerate(mask) if lit)
    if grid == QUADRANTS:
        return QUADRANT_GLYPHS[n]
    if n in (21, 42, 63):  # the left half, the right half and the full block are older characters
        return {21: "▌", 42: "▐", 63: "█"}[n]
    return chr(0x1FB00 + n - 1 - (n > 21) - (n > 42))


def inside(polygon, x, y) -> bool:
    """Whether (x, y) is inside the polygon, by counting edge crossings."""
    hit = False
    for (x1, y1), (x2, y2) in zip(polygon, polygon[1:] + polygon[:1]):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def pixels_wide(rows_tall, ratio, aspect) -> int:
    """How many pixels wide a shape rows_tall cells high is, ratio times as wide as it is high
    on screen. A pixel is half a cell wide in either grid."""
    return max(2, int(round(2 * ratio * rows_tall / aspect)))


def shape(rows_tall, ratio, aspect, grid, lit, colour) -> dict:
    """{(x, y): colour} for the pixels of a shape rows_tall cells high, lit where lit(x, y)
    holds for most of the pixel, x and y running from -1 to 1 across the shape."""
    height = rows_tall * grid[1]
    width = pixels_wide(rows_tall, ratio, aspect)
    found = {}
    for x in range(width):
        for y in range(height):
            hits = sum(1 for i in range(SAMPLES) for j in range(SAMPLES)
                       if lit(2.0 * (x + (i + 0.5) / SAMPLES) / width - 1,
                              2.0 * (y + (j + 0.5) / SAMPLES) / height - 1))
            if hits * 2 >= SAMPLES * SAMPLES:
                found[(x, y)] = colour
    return found


def emblem(rows_tall, aspect=CELL_ASPECT, grid=SEXTANTS) -> dict:
    """The signal's pixels: the oval of light, with the bat left dark in it."""
    return shape(rows_tall, OVAL, aspect, grid,
                 lambda x, y: x * x + y * y <= 1 and not inside(BAT, x, y), LIGHT)


def crescent(rows_tall, aspect=CELL_ASPECT, grid=SEXTANTS) -> dict:
    """The moon's pixels: a full disc less a second one over its upper right."""
    return shape(rows_tall, 1.0, aspect, grid,
                 lambda x, y: x * x + y * y <= 1 and (x - 0.48) ** 2 + (y + 0.22) ** 2 > 0.78 ** 2, MOON)


def pixel_style(fg, bg=None) -> str:
    return "px:%s:%s" % (fg, bg if bg is not None else "base")


def blank(canvas, x, y) -> bool:
    return canvas.cells[y][x] == [" ", "base"]


def raster(canvas, pixels, left, top, grid) -> None:
    """Draw {(x, y): colour} from cell (left, top), on blank cells only, two colours to a cell.
    Where a cell holds the emblem, the beam and the sky, the beam gives way: the emblem's edge
    stays sharp."""
    across, down = grid
    cells = {}
    for (x, y), colour in pixels.items():
        cells.setdefault((left + x // across, top + y // down), {})[(x % across, y % down)] = colour
    for (cx, cy), found in cells.items():
        if not (0 <= cx < canvas.w and 0 <= cy < canvas.h) or not blank(canvas, cx, cy):
            continue
        spots = [found.get((dx, dy)) for dy in range(down) for dx in range(across)]
        colours = set(spots)
        if len(colours) > 2:
            keep = min((c for c in colours if c is not None), key=RANK.index)
            spots = [c if c == keep or c is None else None for c in spots]
            colours = set(spots)
        fg = min((c for c in colours if c is not None), key=RANK.index)
        bg = next((c for c in colours if c != fg), None)
        canvas.put(cx, cy, glyph([c == fg for c in spots], grid), pixel_style(fg, bg))


def signal_width(rows_tall, aspect=CELL_ASPECT) -> int:
    """How many cells wide the oval is."""
    return (pixels_wide(rows_tall, OVAL, aspect) + 1) // 2


def signal_rows(width, height, text_widths, aspect=CELL_ASPECT):
    """How many rows tall the signal is on a screen this size beside text this wide (counted
    from column 0), or None when none fits. It grows past 4 rows only while the checklist keeps
    LIST_ROWS rows below it, and shrinks to leave the text its room."""
    most = max(4, min(SIGNAL_MOST, height - 5 - LIST_ROWS))
    for rows_tall in range(most, SIGNAL_LEAST - 1, -1):
        if width - 3 - signal_width(rows_tall, aspect) > max(text_widths or [0]) + CLEARANCE:
            return rows_tall
    return None


def bat_signal(canvas, rows_tall, aspect=CELL_ASPECT, grid=SEXTANTS, top=1) -> None:
    """The signal in the top right, rows top to top + rows_tall - 1: the oval of light with the
    bat in it, at the end of a beam rising from the lower left."""
    oval = emblem(rows_tall, aspect, grid)
    width = max(x for x, _ in oval) + 1
    height = rows_tall * grid[1]
    reach = 3 * rows_tall  # cells from the beam's start to the oval
    cx, cy = width / 2.0, height / 2.0
    pixels = {(x + reach * 2, y): c for (x, y), c in beam(width, height, reach * 2)
              if ((x + 0.5 - cx) / cx) ** 2 + ((y + 0.5 - cy) / cy) ** 2 > 1}  # the beam stops at the oval
    pixels.update({(x + reach * 2, y): c for (x, y), c in oval.items()})
    raster(canvas, pixels, canvas.w - 3 - signal_width(rows_tall, aspect) - reach, top, grid)


def beam(width, height, reach):
    """The beam's pixels, in the oval's coordinates: a wedge from the bottom left, reach pixels
    away, widening to the oval, brighter in its core near the oval."""
    for x in range(-reach, int(width * 0.4) + 1):
        t = (x + reach) / float(width * 0.4 + reach)
        centre = (height - 0.5) + (height / 2.0 - height + 0.5) * t
        half = 0.6 + height * 0.4 * t
        for y in range(height):
            off = abs(y + 0.5 - centre)
            if off <= half:
                yield (x, y), BEAM_CORE if t > 0.5 and off <= half * 0.5 else BEAM


def text_end(canvas, y) -> int:
    """The last column with anything drawn on row y, or -1."""
    for x in range(canvas.w - 1, -1, -1):
        if not blank(canvas, x, y):
            return x
    return -1


MOON_ROWS = 4
STAR_TONES = ("star0", "star1", "star2", "star3")


def moon(canvas, top_y, aspect=CELL_ASPECT, grid=SEXTANTS) -> None:
    """The crescent, high in the sky to the right, with clear sky around it."""
    pixels = crescent(MOON_ROWS, aspect, grid)
    cells = (max(x for x, _ in pixels) + 2) // 2
    left = int(canvas.w * 0.78) - cells // 2
    canvas.fill(left - 2, top_y, cells + 4, MOON_ROWS + 2, "base")
    raster(canvas, pixels, left, top_y + 1, grid)


def city(canvas, top_y, base_y, seed=11, aspect=CELL_ASPECT, grid=SEXTANTS) -> None:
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
        moon(canvas, top_y, aspect, grid)
    x = 0
    while x < canvas.w:  # the far row
        wide = rnd.choice([4, 5, 6, 7, 8, 9])
        tall = max(3, int(span * rnd.uniform(0.28, 0.62)))
        for yy in range(base_y - tall + 1, base_y + 1):
            canvas.put(x, yy, "█" * min(wide, canvas.w - x), "far")
        roofed = rnd.random() < 0.45
        if roofed:
            canvas.put(x, base_y - tall, "▄" * min(wide, canvas.w - x), "far")
        if rnd.random() < 0.25 and wide >= 5:  # an antenna, standing on a flat top
            tall_mast = rnd.random() < 0.5
            if not roofed:
                canvas.put(x + wide // 2, base_y - tall, "┃" if tall_mast else "╻", "far")
                if tall_mast:
                    canvas.put(x + wide // 2, base_y - tall - 1, "╻", "far")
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
