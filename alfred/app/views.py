"""The screens, as pure functions from the app's state to a Canvas: the status bar on top, the
checklist table that never leaves the screen, a rail beside an open item, the talk drawer under
the list, and the key bar below. They use whatever size the pane has, down to 80 columns:
extra height shows more of the list, the conversation and the draft, never decoration.

`state` is the App (app.py); views read its fields and change nothing.
"""

from __future__ import annotations

import random
import re

from alfred import merge, sources
from alfred.app import model
from alfred.app.canvas import Canvas, cut, shorten, width, wrap
from alfred.text import clean, clean_block

MIN_COLS, MIN_ROWS = 80, 20
NARROW = 100  # below this many columns the rail folds away
RAIL_WIDTH = 30
LINK = re.compile(r"(https?://\S+)")
ASK_RESPOND = "How shall I respond, sir?"
ASK_CHANGE = "What should change, sir?"
ASK_ONE_BY_ONE = "Shall we go through them one by one, sir?"
CITY_ROWS = 10


def draw(state, cols, rows) -> Canvas:
    """The whole screen for the app's state."""
    canvas = Canvas(cols, rows)
    canvas.scroll_limit = 0  # how far the open item's pane can scroll, for the app to clamp to
    if cols < MIN_COLS or rows < MIN_ROWS:
        canvas.put(1, 0, cut("Alfred needs at least %dx%d; this pane is %dx%d." % (
            MIN_COLS, MIN_ROWS, cols, rows), cols - 2), "accent")
        return canvas
    screen = state.screen
    if screen == "talk":
        talk(canvas, state)
    elif screen in ("item", "respond", "change") and state.open_row() is not None:
        item_screen(canvas, state)
    elif state.rows:
        checklist(canvas, state)
    else:
        empty(canvas, state)
    return canvas


# The two bars.

def top(canvas, state, crumb) -> None:
    canvas.fill(0, 0, canvas.w, 1, "bar")
    x = canvas.runs(1, 0, [(" ◉ ", "brand"), ("ALFRED", "brand")])
    if state.popup:
        x = canvas.runs(x, 0, [("  ›  ", "bar"), ("popup", "barlit")])
    canvas.runs(x, 0, [("  ›  ", "bar"), (crumb, "barlit")])
    activity = state.activity()
    if not activity:
        titles = state.watched_titles
        activity = "watching %s" % " · ".join(titles) if titles and canvas.w >= NARROW else "watching"
        if not state.watching:
            activity = "not watching"
    dot = "live" if state.watching or state.activity() else "idle"
    canvas.right(canvas.w - 1, 0, [("●", dot), (" %s   %s " % (cut(activity, canvas.w // 2), state.clock()), "bar")])


def keys(canvas, state, pairs, note=None) -> None:
    y = canvas.h - 1
    canvas.fill(0, y, canvas.w, 1, "bar")
    if state.confirm:
        question = "%s %s" % (state.toast[0] if state.toast else "", state.confirm[0])
        x = canvas.runs(1, y, [(" ? ", "brand"), (" " + cut(clean(question), canvas.w - 30), "barlit")])
        canvas.runs(x + 2, y, [(" y ", "cap"), (" yes", "capt"), ("  ", "bar"), (" n ", "cap"), (" no", "capt")])
        return
    if state.toast:
        text, kind = state.toast
        mark = (" ✓ ", "ok") if kind == "ok" else (" ! ", "brand")
        canvas.runs(1, y, [mark, (" " + cut(clean(text), canvas.w - 6), "barlit")])
        return
    x = 1
    for key, label in pairs:
        x = canvas.runs(x, y, [(" %s " % key, "cap"), (" " + label, "capt")]) + 2
    if note and x + width(note) + 2 < canvas.w:
        canvas.right(canvas.w - 1, y, [(note, "bar")])


# The checklist.

def opening(canvas, state, y) -> int:
    canvas.put(2, y, cut(state.wording.opening(), canvas.w - 4), "accent")
    canvas.put(2, y + 1, cut(state.count_line(), canvas.w - 4), "soft")
    return y + 3


def columns(cols):
    narrow = cols < NARROW
    who = 23 if narrow else 24
    summary = who + (14 if narrow else 16)
    return {"dot": 2, "num": 4, "time": 8, "via": 15, "who": who, "summary": summary,
            "summary_w": cols - 3 - summary}


def checklist(canvas, state) -> None:
    top(canvas, state, "the checklist")
    y = opening(canvas, state, 2)
    col = columns(canvas.w)
    canvas.fill(0, y, canvas.w, 1, "head")
    for x, label in ((col["num"], " #"), (col["time"], "TIME"), (col["via"], "VIA"),
                     (col["who"], "FROM"), (col["summary"], "WHAT THEY NEED")):
        canvas.put(x, y, label, "head")
    blocks = [(row, shorten(row.summary, col["summary_w"], 2)) for row in state.rows]
    heights = [len(lines) + 2 for _, lines in blocks]
    space = canvas.h - 1 - (y + 2) - 2  # rows for items, above the question and the key bar
    first, last = visible(heights, state.cursor, space)
    y += 2
    if first:
        canvas.put(col["summary"], y - 1, "▴ %d more above" % first, "dim")
    for index in range(first, last):
        row, lines = blocks[index]
        y = checklist_row(canvas, row, lines, col, y, index == state.cursor)
    if last < len(blocks):
        canvas.put(col["summary"], y - 1, "▾ %d more below" % (len(blocks) - last), "dim")
    canvas.put(2, y, ASK_ONE_BY_ONE, "bright")
    keys(canvas, state, [("↑↓", "move"), ("↵", "open"), ("space", "one by one"), ("t", "talk"),
                         ("c", "check"), ("q", "quit")])


def checklist_row(canvas, row, lines, col, y, selected) -> int:
    if selected:
        canvas.fill(0, y - 1, canvas.w, len(lines) + 2, "sel")
        for yy in range(y - 1, y + len(lines) + 1):
            canvas.put(0, yy, "▌", "sel_bar")
    bright, soft, dim, text = ("sel_b", "sel_s", "sel_d", "sel") if selected else ("bright", "soft", "dim", "text")
    canvas.put(col["dot"], y, "●", row.urgency + ("_sel" if selected else ""))
    canvas.put(col["num"], y, "%2d" % row.number, bright)
    canvas.put(col["time"], y, row.time, soft, limit=col["via"] - 1)
    canvas.put(col["via"], y, row.via, text, limit=col["who"] - 1)
    canvas.put(col["who"], y, row.who, bright, limit=col["summary"] - 2)
    for offset, line in enumerate(lines):
        canvas.put(col["summary"], y + offset, line, text)
    canvas.put(col["summary"], y + len(lines), cut(row.context, col["summary_w"]), dim)
    return y + len(lines) + 2


def visible(heights, cursor, space):
    """(first, last): the blocks to show so the cursor's is on screen, filling the space."""
    first = 0
    while sum(heights[first:cursor + 1]) > space and first < cursor:
        first += 1
    last = first
    used = 0
    while last < len(heights) and used + heights[last] <= space:
        used += heights[last]
        last += 1
    return first, max(last, min(len(heights), first + 1))


# Nothing open: the quiet city over what Alfred watches.

def empty(canvas, state) -> None:
    top(canvas, state, "the checklist")
    y = 2
    for line in wrap(state.wording.empty(), canvas.w - 4):
        canvas.put(2, y, line, "bright")
        y += 1
    if canvas.h >= 24:
        skyline(canvas, y + 1, y + CITY_ROWS - 1)
        y += CITY_ROWS + 1
    else:
        y += 1
    cols = (4, 14, 28, 40, 52) if canvas.w >= NARROW else (4, 13, 25, 36, 47)
    canvas.fill(0, y, canvas.w, 1, "head")
    for x, label in zip(cols, ("SOURCE", "LOOKS EVERY", "LAST LOOK", "NEXT LOOK", "SINCE YOU LOOKED")):
        canvas.put(x, y, label, "head")
    y += 1
    if not state.watch_rows:
        canvas.put(4, y, "No source is watched. Ask Alfred to watch one (t).", "dim")
        y += 1
    for source in state.watch_rows:
        canvas.put(2, y, "●", "accent_n")
        for x, value, style in zip(cols, (source.title, source.every, source.last, source.next, source.since),
                                   ("bright", "soft", "soft", "soft", "dim")):
            canvas.put(x, y, value, style)
        y += 1
    if state.lookup_titles:
        canvas.put(2, y + 1, cut("Lookups only, never watched:  " + " · ".join(state.lookup_titles),
                                 canvas.w - 4), "dim")
    keys(canvas, state, [("t", "talk"), ("c", "check now"), ("q", "quit")])


def skyline(canvas, top_y, base_y, seed=7) -> None:
    """Gotham at night: a few stars, a row of dark buildings with lit windows."""
    rnd = random.Random(seed)
    for _ in range(canvas.w // 8):
        canvas.put(rnd.randrange(2, canvas.w - 2), rnd.randrange(top_y, max(top_y + 1, base_y - 5)), "·", "star")
    x = 0
    while x < canvas.w:
        wide = rnd.choice([3, 4, 5, 6, 7])
        tall = rnd.choice([1, 2, 2, 3, 3, 4, 4])
        style = rnd.choice(["city", "city2"])
        for yy in range(base_y - tall + 1, base_y + 1):
            canvas.put(x, yy, "█" * min(wide, canvas.w - x), style)
        if rnd.random() < 0.5:
            canvas.put(x, base_y - tall, "▄" * min(wide, canvas.w - x), style)
        if tall >= 3 and rnd.random() < 0.6:
            wx, wy = x + rnd.randrange(1, max(2, wide - 1)), base_y - rnd.randrange(1, tall)
            if wx < canvas.w:
                canvas.put(wx, wy, "▪", "win" if style == "city" else "win2")
        x += wide + rnd.choice([0, 1, 1, 2])


# One item, with the list as a rail.

def item_screen(canvas, state) -> None:
    row = state.open_row()
    of = len(state.rows)
    crumb = {"item": "%d of %d", "respond": "%d of %d  ›  respond",
             "change": "%d of %d  ›  respond  ›  change"}[state.screen] % (row.number, of)
    if canvas.w < NARROW:
        crumb = "‹  %d of %d  ›%s" % (row.number, of, crumb[len("%d of %d" % (row.number, of)):])
        x = 3
    else:
        rail(canvas, state, row)
        x = RAIL_WIDTH + 2
    pane_w = canvas.w - x - 2
    top(canvas, state, crumb)
    bottom = canvas.h - 2
    if state.screen == "item":
        pinned = Canvas(pane_w, 0)
        key_pairs, note = [("a", "acknowledge"), ("r", "respond"), ("n", "next"), ("o", "open"),
                           ("esc", "list")], None
    elif state.screen == "respond":
        pinned = options(row.item, pane_w)
        key_pairs = [("1-3", "choose"), ("esc", "back")]
        note = "Alfred never sends mail itself." if merge.in_mailbox(row.item.get("draft")) else None
    else:
        pinned = change_input(state, pane_w)
        key_pairs, note = [("↵", "redraft"), ("esc", "cancel")], None
    body = detail(row.item, pane_w, state.now, full=state.screen == "item")
    room = bottom - 2 - pinned.h
    canvas.scroll_limit = max(0, body.h - room)
    scroll = min(state.scroll, canvas.scroll_limit)
    blit(canvas, body, x, 2, scroll, room)
    if body.h - scroll > room:
        canvas.put(x + pane_w - 16, 1 + room, "▾ ↑↓ for more", "dim")
    blit(canvas, pinned, x, min(2 + body.h - scroll, bottom - pinned.h), 0, pinned.h)
    keys(canvas, state, key_pairs, note)


def rail(canvas, state, open_row) -> None:
    canvas.fill(0, 1, RAIL_WIDTH, canvas.h - 2, "rail")
    canvas.put(2, 2, "%d OPEN" % len(state.rows), "rail_d")
    index = state.rows.index(open_row)
    fits = max(1, (canvas.h - 6) // 5)
    first = max(0, min(index - fits // 2, len(state.rows) - fits))
    y = 4
    for row in state.rows[first:first + fits]:
        selected = row is open_row
        if selected:
            canvas.fill(0, y - 1, RAIL_WIDTH, 4, "sel")
            for yy in range(y - 1, y + 3):
                canvas.put(0, yy, "▌", "sel_bar")
        canvas.put(2, y, "●", row.urgency + ("_sel" if selected else "_rail"))
        canvas.runs(4, y, [("%d  " % row.number, "sel_b" if selected else "rail_b"),
                           ("%s · %s" % (row.via, row.time), "sel_s" if selected else "rail_d")],
                    limit=RAIL_WIDTH - 1)
        canvas.put(4, y + 1, row.who, "sel_b" if selected else "rail_b", limit=RAIL_WIDTH - 1)
        canvas.put(4, y + 2, shorten(row.summary, RAIL_WIDTH - 6)[0], "sel_s" if selected else "rail_s")
        y += 5
    if first:
        canvas.put(4, 3, "▴ %d more above" % first, "rail_d")
    if first + fits < len(state.rows):
        canvas.put(4, y - 1, "▾ %d more below" % (len(state.rows) - first - fits), "rail_d")


def blit(canvas, source, x, y, top_row, rows) -> None:
    """Copy rows [top_row, top_row + rows) of source onto canvas at (x, y)."""
    for offset in range(max(0, rows)):
        src = top_row + offset
        if not 0 <= src < source.h or not 0 <= y + offset < canvas.h:
            continue
        for col, cell in enumerate(source.cells[src]):
            if x + col < canvas.w and cell[1] != "base":
                canvas.cells[y + offset][x + col] = list(cell)
            elif x + col < canvas.w:
                canvas.cells[y + offset][x + col][0] = cell[0]


class Lines:
    """Lines of styled text for a pane, turned into a Canvas once its height is known."""

    def __init__(self, pane_w):
        self.w = pane_w
        self.parts = []  # (indent, [(text, style)]) per line, or ("box", lines, title)

    def add(self, parts, indent=0):
        self.parts.append((indent, parts))

    def text(self, text, style, indent=0, first="", first_style=None):
        """Wrapped text, links underlined; `first` is a marker before the first line."""
        for number, line in enumerate(wrap(text, self.w - indent - width(first))):
            lead = [(first, first_style or style)] if number == 0 and first else \
                [(" " * width(first), style)] if first else []
            self.add(lead + linked(line, style), indent)

    def blank(self):
        self.parts.append((0, []))

    def frame(self, lines, title, dim_until=0):
        self.parts.append(("box", lines, title, dim_until))

    def canvas(self) -> Canvas:
        height = sum(len(part[1]) + 2 if part[0] == "box" else 1 for part in self.parts)
        out = Canvas(self.w, height)
        y = 0
        for part in self.parts:
            if part[0] == "box":
                _, lines, title, dim_until = part
                out.box(0, y, self.w, len(lines) + 2, "box", title=title, title_style="accent")
                for number, line in enumerate(lines):
                    out.put(3, y + 1 + number, line, "dim" if number < dim_until else "bright", limit=self.w - 2)
                y += len(lines) + 2
                continue
            indent, runs = part
            out.runs(indent, y, runs, limit=self.w)
            y += 1
        return out


def linked(line, style):
    """A line as runs, its links in the link style."""
    return [(piece, "link" if LINK.fullmatch(piece) else style) for piece in LINK.split(line) if piece]


def head(lines, item, now, who=True) -> None:
    urgency = item.get("urgency") or "later"
    row_where = " · ".join(p for p in (sources.title(item.get("source")), clean(item.get("where"), 40),
                                       model.when(item.get("asked_at") or item.get("first_seen_at"), now))
                           if p)
    lines.add([("● ", urgency), (urgency.upper(), urgency), ("   " + row_where, "soft")])
    lines.text(clean(item.get("title")), "bright")
    if who:
        lines.add([("from ", "dim"), (clean(item.get("from"), 60), "text")])
    lines.blank()


def draft_frame(lines, item) -> None:
    draft = item.get("draft") or {}
    if not draft.get("text"):
        lines.add([("No draft yet.", "dim")])
        return
    room = lines.w - 6
    header = []
    if merge.in_mailbox(draft):
        header = [part for line in model.draft_lines(item)[:2] for part in wrap(line, room)] + [""]
    body = [part for paragraph in model.draft_lines(item)[3 if header else 0:]
            for part in (wrap(paragraph, room) if paragraph else [""])]
    title = "DRAFT  →  " + model.destination(item)
    if draft.get("needs_input"):
        title += "  ·  needs your input"
    lines.frame(header + body, title, dim_until=len(header))


def detail(item, pane_w, now, full=True) -> Canvas:
    """The item: what is asked, what research found with its links, and the draft."""
    lines = Lines(pane_w)
    head(lines, item, now, who=full or not merge.in_mailbox(item.get("draft")))
    if full:
        research = item.get("research") or {}
        lines.add([("THE ASK", "accent")])
        lines.text(clean(research.get("brief") or item.get("why")), "text")
        excerpt = clean(item.get("excerpt"))
        if excerpt:
            lines.text("“%s”" % excerpt, "dim", indent=0)
        lines.blank()
        if merge.maybe_sent(item):
            lines.text("This reply may have been sent already. Check the conversation first.", "warn")
            lines.blank()
        facts = research.get("facts") or []
        warnings = research.get("warnings") or []
        if facts or warnings:
            lines.add([("WHAT I FOUND", "accent")])
            for fact in facts:
                text = clean(fact.get("text")) + ("  (internal)" if fact.get("internal") else "")
                lines.text(text, "text", first="▸ ", first_style="accent_n")
                if fact.get("link"):
                    lines.add([(clean(fact.get("link")), "link")], indent=2)
            for warning in warnings:
                lines.text(clean(warning), "warn", first="! ", first_style="warn")
            lines.blank()
    draft_frame(lines, item)
    return lines.canvas()


def options(item, pane_w) -> Canvas:
    lines = Lines(pane_w)
    lines.blank()
    lines.add([(ASK_RESPOND, "accent")])
    for key, title, about in model.respond_options(item):
        lines.add([(" %s " % key, "opt_n"), ("  %-26s" % title, "opt_t"), (about, "soft")], indent=1)
    if merge.sends(item.get("draft")):
        lines.add([("1 sends exactly the text above. Nothing else is sent.", "dim")])
    return lines.canvas()


def change_input(state, pane_w) -> Canvas:
    out = Canvas(pane_w, 7)
    out.put(0, 1, ASK_CHANGE, "accent")
    out.fill(0, 2, pane_w, 3, "input")
    text = state.note[-(pane_w - 8):] if width(state.note) > pane_w - 8 else state.note
    x = out.runs(2, 3, [("› ", "input"), (text, "input")])
    out.put(x, 3, " ", "cursor")
    out.put(0, 6, cut("Alfred redrafts it with your note and shows you the new text before "
                      "anything is sent.", pane_w), "dim")
    return out


# Talking to Alfred: the list stays above, the conversation in a drawer.

def talk(canvas, state) -> None:
    top(canvas, state, "talk")
    y = opening(canvas, state, 2) if state.rows else 2
    if not state.rows:
        canvas.put(2, y, cut(state.wording.empty(), canvas.w - 4), "bright")
        y += 2
    room = max(0, min(len(state.rows), (canvas.h - 12) // 3))
    for row in state.rows[:room]:
        canvas.put(2, y, "●", row.urgency)
        canvas.runs(4, y, [("%2d" % row.number, "bright"), ("  %-6s" % row.time, "soft"),
                           ("%-8s" % cut(row.via, 7), "soft"), ("%-14s" % cut(row.who, 13), "bright")])
        canvas.put(42, y, shorten(row.summary, canvas.w - 44)[0], "text")
        y += 1
    if len(state.rows) > room:
        canvas.put(4, y, "▾ %d more on the checklist" % (len(state.rows) - room), "dim")
        y += 1
    drawer = y + 1
    canvas.fill(0, drawer, canvas.w, canvas.h - 1 - drawer, "drawer")
    canvas.put(0, drawer, "─" * canvas.w, "drawer_r")
    canvas.put(2, drawer, " TALK ", "drawer_a")
    lines = transcript_lines(state, canvas.w)
    space = canvas.h - 3 - (drawer + 1)
    shown = lines[max(0, len(lines) - space - state.talk_scroll):len(lines) - state.talk_scroll or None]
    y = drawer + 1
    for runs in shown:
        canvas.runs(0, y, runs)
        y += 1
    input_line(canvas, state)
    keys(canvas, state, [("↵", "send"), ("esc", "close talk")] if not state.proposal else
         [("y", "run it"), ("n", "no"), ("esc", "close talk")])


def transcript_lines(state, cols) -> list:
    """The conversation as screen lines of runs, oldest first, with any setup change waiting."""
    out = []
    text_w = cols - 16
    for who, text in state.transcript:
        label, label_style, style = {"you": ("you", "drawer_d", "drawer_b"),
                                     "alfred": ("alfred", "drawer_a", "drawer"),
                                     "note": ("·", "drawer_d", "drawer_d")}[who]
        first = True
        for paragraph in clean_block(text).split("\n"):
            for line in wrap(paragraph, text_w) if paragraph else [""]:
                lead = ("%10s  " % label, label_style) if first else (" " * 12, style)
                out.append([lead] + [(piece, "drawer_l" if LINK.fullmatch(piece) else style)
                                     for piece in LINK.split(line) if piece])
                first = False
        out.append([])
    if state.proposal:
        out.append([(" " * 12, "drawer"), ("SETUP CHANGE  ", "drawer_a"),
                    (cut(state.proposal.command, cols - 50), "drawer_b"), ("    ", "drawer"),
                    (" y ", "drawer_cap"), (" run it   ", "drawer_capt"), (" n ", "drawer_cap"),
                    (" no", "drawer_capt")])
    return out


def input_line(canvas, state) -> None:
    y = canvas.h - 2
    canvas.fill(2, y, canvas.w - 4, 1, "input")
    if state.proposal:
        canvas.put(3, y, "› y runs this setup change, n declines it", "placeholder")
        return
    room = canvas.w - 10
    text = state.talk_input
    while width(text) > room:
        text = text[1:]
    x = canvas.runs(3, y, [("› ", "input"), (text, "input")])
    canvas.put(x, y, " ", "cursor")
    if not state.talk_input:
        hint = "Ask Alfred anything" if state.session_ready() else state.session_note()
        canvas.put(x + 2, y, cut(hint, canvas.w - x - 6), "placeholder")
