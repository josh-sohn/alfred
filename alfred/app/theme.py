"""The look: charcoal, signal yellow and keycaps. Colours are xterm-256 indices 16 to 255 only,
so a terminal's own 16-colour theme cannot shift them. Inside herdr the screen's own
background is the pane's (None: the terminal's default), so Alfred sits flush with the other
panes; the bars, the rail and the highlighted row keep theirs."""

from __future__ import annotations

CHARCOAL = 234
BAR = 236
RAIL = 235
YELLOW = 221
URGENCY = {"now": 203, "today": 215, "later": 244}


def styles(base_bg=CHARCOAL) -> dict:
    """Style name -> (foreground, background, attributes); background None is the terminal's."""
    s = {
        "base": (252, base_bg, ()), "text": (252, base_bg, ()), "soft": (248, base_bg, ()),
        "dim": (244, base_bg, ()), "faint": (240, base_bg, ()), "bright": (255, base_bg, ("bold",)),
        "accent": (YELLOW, base_bg, ("bold",)), "accent_n": (YELLOW, base_bg, ()),
        "link": (110, base_bg, ("underline",)), "box": (YELLOW, base_bg, ()),
        "warn": (215, base_bg, ()),
        "bar": (245, BAR, ()), "barlit": (252, BAR, ()), "brand": (YELLOW, BAR, ("bold",)),
        "live": (YELLOW, BAR, ()), "idle": (240, BAR, ()), "ok": (114, BAR, ("bold",)),
        "cap": (CHARCOAL, 250, ("bold",)), "capt": (248, BAR, ()),
        "head": (243, BAR, ("bold",)),
        "sel": (252, BAR, ()), "sel_b": (255, BAR, ("bold",)), "sel_s": (248, BAR, ()),
        "sel_d": (244, BAR, ()), "sel_bar": (YELLOW, BAR, ()),
        "rail": (252, RAIL, ()), "rail_b": (255, RAIL, ("bold",)), "rail_d": (243, RAIL, ()),
        "rail_s": (248, RAIL, ()),
        "drawer": (252, RAIL, ()), "drawer_a": (YELLOW, RAIL, ("bold",)), "drawer_d": (244, RAIL, ()),
        "drawer_b": (255, RAIL, ("bold",)), "drawer_l": (110, RAIL, ("underline",)),
        "drawer_cap": (CHARCOAL, 250, ("bold",)), "drawer_capt": (248, RAIL, ()),
        "drawer_r": (238, RAIL, ()),
        "input": (255, BAR, ()), "cursor": (BAR, YELLOW, ()), "placeholder": (242, BAR, ()),
        "opt_n": (CHARCOAL, YELLOW, ("bold",)), "opt_t": (255, base_bg, ("bold",)),
        "city": (236, base_bg, ()), "city2": (237, base_bg, ()), "star": (240, base_bg, ()),
        "win": (94, 236, ()), "win2": (94, 237, ()),
    }
    for urgency, colour in URGENCY.items():
        s[urgency] = (colour, base_bg, ("bold",))
        s[urgency + "_sel"] = (colour, BAR, ("bold",))
        s[urgency + "_rail"] = (colour, RAIL, ("bold",))
    return s
