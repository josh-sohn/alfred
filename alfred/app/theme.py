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
SOURCE_MODES = {"src_watched": YELLOW, "src_off": 110}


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
        "head": (243, BAR, ("bold",)), "head_a": (YELLOW, BAR, ()),
        "sel": (252, BAR, ()), "sel_b": (255, BAR, ("bold",)), "sel_s": (248, BAR, ()),
        "sel_d": (244, BAR, ()), "sel_bar": (YELLOW, BAR, ()),
        "rail": (252, RAIL, ()), "rail_b": (255, RAIL, ("bold",)), "rail_d": (243, RAIL, ()),
        "rail_s": (248, RAIL, ()), "rail_a": (YELLOW, RAIL, ()),
        "drawer": (252, RAIL, ()), "drawer_a": (YELLOW, RAIL, ("bold",)), "drawer_d": (244, RAIL, ()),
        "drawer_b": (255, RAIL, ("bold",)), "drawer_l": (110, RAIL, ("underline",)),
        "drawer_cap": (CHARCOAL, 250, ("bold",)), "drawer_capt": (248, RAIL, ()),
        "drawer_r": (238, RAIL, ()),
        "input": (255, BAR, ()), "cursor": (BAR, YELLOW, ()), "placeholder": (242, BAR, ()),
        "opt_n": (CHARCOAL, YELLOW, ("bold",)), "opt_t": (255, base_bg, ("bold",)),
        "tab_on": (YELLOW, BAR, ("bold", "underline")), "tab_off": (245, BAR, ()),
        "tab_sep": (239, BAR, ()), "bar_d": (243, BAR, ()),
        "drawer_box": (YELLOW, RAIL, ()), "drawer_box_t": (YELLOW, RAIL, ("bold",)),
        "seg_on": (CHARCOAL, YELLOW, ("bold",)), "seg_off": (246, base_bg, ()), "seg_off_sel": (246, BAR, ()),
        "ink_sel": (YELLOW, BAR, ("bold",)),
        "far": (235, base_bg, ()), "near": (236, base_bg, ()), "near2": (237, base_bg, ()),
        "near_on_far": (236, 235, ()), "near2_on_far": (237, 235, ()),
        "lit": (136, 236, ()), "lit2": (94, 236, ()), "lit_n2": (94, 237, ()), "lit_far": (94, 235, ()),
        "star0": (239, base_bg, ()), "star1": (241, base_bg, ()), "star2": (243, base_bg, ()),
        "star3": (246, base_bg, ()),
    }
    for name, colour in list(URGENCY.items()) + list(SOURCE_MODES.items()):
        s[name] = (colour, base_bg, ("bold",) if name in URGENCY else ())
        s[name + "_sel"] = (colour, BAR, s[name][2])
        s[name + "_rail"] = (colour, RAIL, s[name][2])
    return s


def resolve(styles, name, base_bg):
    """A style by name; "px:<fg>:<bg>" is a pixel of art.py, "base" as the screen's background."""
    if name.startswith("px:"):
        fg, bg = name[3:].split(":")
        return (int(fg) if fg != "base" else base_bg, int(bg) if bg != "base" else base_bg, ())
    return styles.get(name, styles["base"])
