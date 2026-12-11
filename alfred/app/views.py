"""The screens, as pure functions from the app's state to a Canvas: the top bar with its two
tabs (the checklist and the sources), the checklist table that never leaves the screen with the
bat signal over it while anything is open, a rail beside an open item, the talk drawers, the
city when nothing is open, and the key bar below. They use whatever size the pane has, down to
80 columns: extra height shows more of the list, the conversation, the draft and the sky.

`state` is the App (app.py); views read its fields and change nothing.
"""

from __future__ import annotations

import re

from alfred import merge
from alfred.app import art, model
from alfred.app.canvas import Canvas, cut, shorten, width, wrap
from alfred.text import clean, clean_block

MIN_COLS, MIN_ROWS = 80, 20
NARROW = 100  # below this many columns the rail folds into one line, and tables lose a column
RAIL_WIDTH = 30
LINK = re.compile(r"(https?://\S+)")
ASK_RESPOND = "How shall I respond, sir?"
ASK_CHANGE = "What should change, sir?"
ASK_ONE_BY_ONE = "Shall we go through them one by one, sir?"
MODE_OFFSETS = {"watched": 0, "lookup": 10, "off": 18}  # each mode's place in the MODE column
MODE_DOTS = {"watched": "●", "lookup": "○", "off": "·"}
ITEM_SCREENS = ("item", "respond", "change", "talk_item")
TEXT_SCREENS = ("change", "talk", "talk_item")


def draw(state, cols, rows) -> Canvas:
    """The whole screen for the app's state."""
    canvas = Canvas(cols, rows)
    canvas.scroll_limit = 0  # how far the open item's pane can scroll, for the app to clamp to
    canvas.talk_scroll_limit = 0  # how far back the talk drawer can scroll
    canvas.too_small = cols < MIN_COLS or rows < MIN_ROWS
    if canvas.too_small:
        canvas.put(1, 0, cut("Alfred needs at least %dx%d; this pane is %dx%d." % (
            MIN_COLS, MIN_ROWS, cols, rows), cols - 2), "accent")
        return canvas
    screen = state.screen
    if screen == "sources":
        sources_tab(canvas, state)
    elif screen == "talk":
        talk(canvas, state)
    elif screen in ITEM_SCREENS and state.open_row() is not None:
        item_screen(canvas, state)
    elif state.rows:
        checklist(canvas, state)
    else:
        empty(canvas, state)
    return canvas


# The two bars.

def top(canvas, state, crumb=(), tab="checklist") -> None:
    """The brand, the two tabs with where you are (crumb, its steps) after the checklist's, and
    on the right what Alfred is doing and the time. The tabs are always whole; the room left
    goes to the crumb's first step, then to what Alfred is doing, then to the crumb's other
    steps, each cut with "…" when it does not fit, and the last two left out when not even a
    word does."""
    canvas.fill(0, 0, canvas.w, 1, "bar")
    count = len(state.rows)
    checklist = [(" ◉ ", "brand"), ("ALFRED", "brand"), ("    ", "bar"),
                 ("checklist" + (" %d" % count if count else ""), "tab_on" if tab == "checklist" else "tab_off")]
    sources = [("   │   ", "tab_sep"), ("sources", "tab_on" if tab == "sources" else "tab_off")]
    if state.popup:
        sources.append(("   popup", "bar_d"))
    clock = "   %s " % state.clock()
    spare = canvas.w - 4 - width("●" + clock) - sum(width(text) for text, _ in checklist + sources)
    lead = "  ›  "
    activity = state.activity()
    if not activity:
        titles = state.watched_titles
        activity = "not watching" if not state.watching else \
            "watching %s" % " · ".join(titles) if titles and canvas.w >= NARROW else "watching"
        if activity.startswith("watching ") and \
                width(" " + activity) + sum(width(lead + step) for step in crumb) > spare:
            activity = "watching"  # the names of what is watched give way to where you are
    first = lead + shorten(crumb[0], spare - width(lead))[0] if crumb else ""
    doing = whole_words(" ", activity, spare - width(first))
    rest = whole_words(lead, lead.join(crumb[1:]), spare - width(first) - width(doing))
    parts = checklist + ([(first + rest, "barlit")] if first else []) + sources
    right = [("●", "live" if state.watching or state.activity() else "idle"),
             (doing + clock, "bar")]
    canvas.runs(1, 0, parts)
    canvas.right(canvas.w - 1, 0, right)


def whole_words(lead, text, room) -> str:
    """lead and text in at most room cells, text cut after a word with "…"; nothing when not
    even its first word fits."""
    room -= width(lead)
    first, _, more = text.partition(" ")
    if not text or width(first + (" …" if more else "")) > room:
        return ""
    return lead + shorten(text, room)[0]


def keys(canvas, state, pairs, note=None) -> None:
    """The key bar; a question waiting for y or n, or a line saying what just happened, takes
    its place until the next key."""
    y = canvas.h - 1
    canvas.fill(0, y, canvas.w, 1, "bar")
    if state.confirm and not state.typing():
        question = "%s %s" % (state.confirm[0], state.toast_text() if state.toast else "")
        x = canvas.runs(1, y, [(" ? ", "brand"), (" " + shorten(clean(question), canvas.w - 30)[0], "barlit")])
        canvas.runs(x + 2, y, [(" y ", "cap"), (" yes", "capt"), ("  ", "bar"), (" n ", "cap"), (" no", "capt")])
        return
    if state.toast:
        _, kind, command, _ = state.toast
        text = clean(state.toast_text())
        room = canvas.w - 7
        if command and width(text) + width(command) + 12 < canvas.w:
            canvas.right(canvas.w - 1, y, [(command + " ", "bar_d")])
            room -= width(command) + 3
        mark = (" ✓ ", "ok") if kind == "ok" else (" ! ", "brand")
        canvas.runs(1, y, [mark, (" " + shorten(text, room)[0], "barlit")])
        return
    x = 1
    for key, label in pairs:
        x = canvas.runs(x, y, [(" %s " % key, "cap"), (" " + label, "capt")]) + 2
    if note and x + width(note) + 2 < canvas.w:
        canvas.right(canvas.w - 1, y, [(note, "bar")])


# The checklist, with the bat signal over it while anything is open.

def heading(canvas, state) -> int:
    """The opening line and a count line beside the bat signal, which takes the rows it needs
    from row 1 down; the row the list starts on. The count line is one that leaves the signal
    its largest size, when one does."""
    first = cut(state.wording.opening(), canvas.w - 4)

    def rows(line):
        return art.signal_rows(canvas.w, [2 + width(first), 2 + width(line)], state.aspect) or 0

    best = max([rows(line) for line in state.wording.count_lines(len(state.rows))] + [0])
    line = cut(state.count_line(lambda candidate: rows(candidate) == best), canvas.w - 4)
    tall = rows(line)
    block = max(4, tall)
    y = 1 + (block - 2) // 2
    canvas.put(2, y, first, "accent")
    canvas.put(2, y + 1, line, "soft")
    if tall:
        art.bat_signal(canvas, tall, state.aspect, state.grid)
    return block + 1


def columns(cols):
    narrow = cols < NARROW
    who = 23 if narrow else 24
    summary = who + (14 if narrow else 16)
    return {"dot": 2, "num": 4, "time": 8, "via": 15, "who": who, "summary": summary,
            "summary_w": cols - 3 - summary}


def checklist(canvas, state) -> None:
    top(canvas, state)
    y = heading(canvas, state)
    col = columns(canvas.w)
    canvas.fill(0, y, canvas.w, 1, "head")
    for x, label in ((col["num"], " #"), (col["time"], "TIME"), (col["via"], "VIA"),
                     (col["who"], "FROM"), (col["summary"], "WHAT THEY NEED")):
        canvas.put(x, y, label, "head")
    blocks = [(row, shorten(row.summary, col["summary_w"], 2)) for row in state.rows]
    heights = [len(lines) + 2 for _, lines in blocks]
    space = canvas.h - 2 - (y + 2)  # rows for items, down to the question above the key bar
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
    pairs = [("↑↓", "move"), ("↵", "open"), ("space", "one by one"), ("t", "talk")]
    if canvas.w >= NARROW:
        pairs.append(("c", "check now"))
    keys(canvas, state, pairs + [("tab", "sources"), ("q", "quit")])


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


# Nothing open: Gotham at night, the whole pane.

def empty(canvas, state) -> None:
    top(canvas, state)
    y = 2
    for line in wrap(state.wording.empty(), canvas.w - 4):
        canvas.put(2, y, line, "bright")
        y += 1
    art.city(canvas, y + 1, canvas.h - 2, aspect=state.aspect, grid=state.grid)
    keys(canvas, state, [("t", "talk"), ("c", "check now"), ("tab", "sources"), ("q", "quit")])


# The sources tab: what Alfred watches, and how often it looks.

def source_columns(cols):
    """Where each column of the sources tab starts; at 80 columns LAST LOOK is left out."""
    mode, every = 14, 42
    if cols >= NARROW:
        return {"source": 4, "mode": mode, "every": every, "last": every + 12, "next": every + 24,
                "since": every + 36, "next_title": "NEXT LOOK"}
    return {"source": 4, "mode": mode, "every": every, "last": None, "next": every + 12,
            "since": every + 20, "next_title": "NEXT"}


def sources_tab(canvas, state) -> None:
    top(canvas, state, tab="sources")
    wide = canvas.w >= NARROW
    canvas.put(2, 2, "What I watch for you, sir, and how often I look.", "accent")
    canvas.put(2, 3, "Each change here is the same as running alfred setup yourself%s" % (
        ", and holds from the next look." if wide else "."), "soft", limit=canvas.w - 2)
    col = source_columns(canvas.w)
    canvas.fill(0, 5, canvas.w, 1, "head")
    heads = [("source", "SOURCE"), ("mode", "MODE"), ("every", "EVERY"), ("last", "LAST LOOK"),
             ("next", col["next_title"]), ("since", "SINCE YOU LOOKED")]
    for key, label in heads:
        if col[key] is not None:
            canvas.put(col[key], 5, label, "head")
    found = state.source_rows
    gap = 2 if 9 + 2 * len(found) <= canvas.h - 1 else 1
    y = 7
    first = max(0, state.source_cursor - (canvas.h - 11) // gap)
    for index in range(first, len(found)):
        if y > canvas.h - 4:
            break
        source_row(canvas, found[index], index == state.source_cursor, y, col)
        y += gap
    if not found:
        canvas.put(4, y, "Alfred has no sources.", "dim")
        y += gap
    rest = "Hours, ignored channels and your name: ask me in talk." if wide else \
        "Hours and the rest: ask me in talk."
    canvas.put(2, y, "Looks %s. %s" % (model.hours(state.cfg), rest), "dim", limit=canvas.w - 2)
    pairs = [("↑↓", "move"), ("←→", "mode"), ("- +", "how often" if wide else "every")]
    if wide:
        pairs.append(("t", "talk"))
    keys(canvas, state, pairs + [("tab", "checklist"), ("q", "quit")])


def source_row(canvas, row, selected, y, col) -> None:
    if selected:
        canvas.fill(0, y, canvas.w, 1, "sel")
        canvas.put(0, y, "▌", "sel_bar")
    on = "_sel" if selected else ""
    canvas.put(2, y, MODE_DOTS[row.mode], "src_" + row.mode + on)
    name = ("sel_b" if selected else "bright") if row.mode != "off" else ("sel_s" if selected else "dim")
    canvas.put(col["source"], y, row.title, name, limit=col["mode"] - 1)
    for mode in row.modes:
        canvas.put(col["mode"] + MODE_OFFSETS[mode], y, " %s " % mode,
                   "seg_on" if mode == row.mode else "seg_off" + on)
    if row.mode == "watched":
        if selected:
            canvas.runs(col["every"] - 2, y, [("− ", "ink_sel"), (model.every(row.interval), "sel_b"),
                                               ("  +", "ink_sel")])
        else:
            canvas.put(col["every"], y, model.every(row.interval), "soft")
        if col["last"] is not None:
            canvas.put(col["last"], y, row.last, "sel_s" if selected else "soft")
        canvas.put(col["next"], y, row.next, "sel_s" if selected else "soft")
    else:
        canvas.put(col["every"], y, "·", "sel_d" if selected else "faint")
    canvas.put(col["since"], y, shorten(row.since, canvas.w - 2 - col["since"])[0],
               "sel_s" if selected else "soft")


# One item: who, where and when in the rail; the summary, the rest and the draft in the body.

def item_screen(canvas, state) -> None:
    row = state.open_row()
    wide = canvas.w >= NARROW
    place = "off the list" if state.gone else "%d of %d" % (row.number, len(state.rows))
    where = place if wide else "‹  %s  ›" % place
    steps = {"item": (), "respond": ("respond",), "change": ("respond", "change"),
             "talk_item": ("talk",)}[state.screen]
    top(canvas, state, (where,) + steps)
    if wide:
        rail(canvas, state, row)
        x, y, pane_w = RAIL_WIDTH + 2, 2, canvas.w - RAIL_WIDTH - 4
    else:
        band(canvas, row, state.gone is not None)
        x, y, pane_w = 3, 3, canvas.w - 6
    if state.screen == "talk_item":
        talk_about(canvas, state, row, x, y, pane_w)
        return
    bottom = canvas.h - 2
    from_talk = state.talk_redraft == row.id
    body = detail(row.item, pane_w, full=state.screen == "item", from_talk=from_talk)
    if state.screen == "item":
        pinned = Canvas(pane_w, 0)
        key_pairs = [("a", "acknowledge"), ("r", "respond"), ("t", "talk about it" if wide else "talk"),
                     ("n", "next"), ("o", "open"), ("esc", "list")]
        note = None
    elif state.screen == "respond":
        pinned = options(row.item, pane_w, roomy=True)
        if body.h + pinned.h > bottom - y:
            pinned = options(row.item, pane_w, roomy=False)
        key_pairs = [("1-3", "choose"), ("esc", "back")]
        note = "Alfred never sends mail itself." if merge.in_mailbox(row.item.get("draft")) else None
    else:
        pinned = change_input(state, pane_w)
        key_pairs, note = [("esc", "list")] if state.gone else [("↵", "redraft"), ("esc", "cancel")], None
    room = bottom - y - pinned.h
    canvas.scroll_limit = max(0, body.h - room)
    scroll = min(state.scroll, canvas.scroll_limit)
    blit(canvas, body, x, y, scroll, room)
    if body.h - scroll > room:
        canvas.put(x + pane_w - 14, y + room - 1, " ▾ ↑↓ for more", "dim")
    blit(canvas, pinned, x, min(y + body.h - scroll, bottom - pinned.h), 0, pinned.h)
    keys(canvas, state, key_pairs, note)


def rail(canvas, state, open_row) -> None:
    """The open items down the left: number, source and time; who; where. The open one lit."""
    canvas.fill(0, 1, RAIL_WIDTH, canvas.h - 2, "rail")
    canvas.put(2, 2, "%d OPEN" % len(state.rows), "rail_d")
    index = open_row.number - 1
    fits = max(1, (canvas.h - 6) // 5)
    first = max(0, min(index - fits // 2, len(state.rows) - fits))
    y = 4
    for row in state.rows[first:first + fits]:
        selected = row is open_row
        if selected:
            canvas.fill(0, y - 1, RAIL_WIDTH, 5, "sel")
            for yy in range(y - 1, y + 4):
                canvas.put(0, yy, "▌", "sel_bar")
        canvas.put(2, y, "●", row.urgency + ("_sel" if selected else "_rail"))
        canvas.runs(4, y, [("%d  " % row.number, "sel_b" if selected else "rail_b"),
                           ("%s · %s" % (row.via, row.time), "sel_s" if selected else "rail_d")],
                    limit=RAIL_WIDTH - 1)
        canvas.put(4, y + 1, row.who, "sel_b" if selected else "rail_b", limit=RAIL_WIDTH - 1)
        canvas.put(4, y + 2, shorten(row.where, RAIL_WIDTH - 6)[0], "sel_s" if selected else "rail_s")
        y += 5
    if first:
        canvas.put(4, 3, "▴ %d more above" % first, "rail_d")
    if first + fits < len(state.rows):
        canvas.put(4, y - 1, "▾ %d more below" % (len(state.rows) - first - fits), "rail_d")


def band(canvas, row, gone) -> None:
    """Below 100 columns the rail folds into one line under the top bar, in the rail's colours."""
    canvas.fill(0, 1, canvas.w, 1, "rail")
    canvas.runs(2, 1, [("●", row.urgency + "_rail"), ("   " if gone else "  %d   " % row.number, "rail_b"),
                       (" · ".join(p for p in (row.via, row.where, row.time) if p) + "   ", "rail_s"),
                       (row.who, "rail_b")], limit=canvas.w - 2)


def blit(canvas, source, x, y, top_row, rows) -> None:
    """Copy rows [top_row, top_row + rows) of source onto canvas at (x, y); where the source
    has the plain background the canvas keeps its own."""
    for offset in range(max(0, rows)):
        src = top_row + offset
        if not 0 <= src < source.h or not 0 <= y + offset < canvas.h:
            continue
        for col, cell in enumerate(source.cells[src]):
            if x + col >= canvas.w:
                break
            if cell[1] != "base":
                canvas.cells[y + offset][x + col] = list(cell)
            else:
                canvas.cells[y + offset][x + col][0] = cell[0]


class Lines:
    """Lines of styled text for a pane, turned into a Canvas once its height is known."""

    def __init__(self, pane_w, base="base"):
        self.w = pane_w
        self.base = base
        self.parts = []  # (indent, [(text, style)]) per line, or ("box", ...) for a frame

    def add(self, parts, indent=0):
        self.parts.append((indent, parts))

    def text(self, text, style, indent=0, first="", first_style=None, link="link"):
        """Wrapped text, links underlined; `first` is a marker before the first line, and the
        lines after it are indented to match."""
        for number, line in enumerate(wrap(text, self.w - indent - width(first))):
            lead = [(first, first_style or style)] if number == 0 and first else \
                [(" " * width(first), style)] if first else []
            self.add(lead + linked(line, style, link), indent)

    def blank(self):
        self.parts.append((0, []))

    def frame(self, lines, title, dim_until=0, indent=0, styles=("box", "accent", "dim", "bright")):
        self.parts.append(("box", lines, title, dim_until, indent, styles))

    def canvas(self) -> Canvas:
        height = sum(len(part[1]) + 2 if part[0] == "box" else 1 for part in self.parts)
        out = Canvas(self.w, height, self.base)
        y = 0
        for part in self.parts:
            if part[0] == "box":
                _, lines, title, dim_until, indent, (box, title_style, dim, bright) = part
                out.box(indent, y, self.w - indent, len(lines) + 2, box, title=title, title_style=title_style)
                for number, line in enumerate(lines):
                    out.put(indent + 3, y + 1 + number, line, dim if number < dim_until else bright,
                            limit=self.w - 2)
                y += len(lines) + 2
                continue
            indent, runs = part
            out.runs(indent, y, runs, limit=self.w)
            y += 1
        return out


def linked(line, style, link="link"):
    """A line as runs, its links in the link style."""
    return [(piece, link if LINK.fullmatch(piece) else style) for piece in LINK.split(line) if piece]


def draft_frame(lines, item, lead="DRAFT", indent=0, styles=None) -> None:
    """The draft in a frame titled with where it goes; for mail, To and Subject over it."""
    draft = item.get("draft") or {}
    if not draft.get("text"):
        lines.add([("No draft yet.", styles[2] if styles else "dim")], indent=indent)
        return
    room = lines.w - indent - 6
    header = []
    if merge.in_mailbox(draft):
        header = [part for line in model.draft_lines(item)[:2] for part in wrap(line, room)] + [""]
    body = [part for paragraph in model.draft_lines(item)[3 if header else 0:]
            for part in (wrap(paragraph, room) if paragraph else [""])]
    title = "%s  →  %s" % (lead, model.destination(item))
    if draft.get("needs_input"):
        title += "  ·  needs your input"
    lines.frame(header + body, title, dim_until=len(header), indent=indent,
                **({"styles": styles} if styles else {}))


def detail(item, pane_w, full=True, from_talk=False) -> Canvas:
    """The body of an open item: its summary as a title; then (full) what is asked and what
    research found, with links; then the draft. Who, where and when are in the rail."""
    lines = Lines(pane_w)
    lines.text(clean(item.get("title")) or clean(item.get("why")), "bright")
    lines.blank()
    if full:
        research = item.get("research") or {}
        lines.add([("THE ASK", "accent")])
        lines.text(clean(research.get("brief") or item.get("why")), "text")
        excerpt = clean(item.get("excerpt"))
        if excerpt:
            lines.text(excerpt + "”", "dim", first="“")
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
    draft_frame(lines, item, "NEW DRAFT, FROM YOUR TALK" if from_talk else "DRAFT")
    return lines.canvas()


def options(item, pane_w, roomy=True) -> Canvas:
    """The ways to respond; roomy puts a blank line between them, when the pane has the rows."""
    lines = Lines(pane_w)
    lines.blank()
    lines.add([(ASK_RESPOND, "accent")])
    for key, title, about in model.respond_options(item):
        if roomy:
            lines.blank()
        lines.add([(" %s " % key, "opt_n"), ("  %-26s" % title, "opt_t"), (about, "soft")])
    if merge.sends(item.get("draft")):
        if roomy:
            lines.blank()
        lines.add([("1 sends exactly the text above. Nothing else is sent.", "dim")])
    return lines.canvas()


def change_input(state, pane_w) -> Canvas:
    note = wrap("Alfred redrafts it with your note and shows you the new text before anything is sent.",
                pane_w)
    out = Canvas(pane_w, 7 + len(note))
    out.put(0, 1, ASK_CHANGE, "accent")
    out.fill(0, 3, pane_w, 3, "input")
    text = state.note
    while width(text) > pane_w - 8:
        text = text[1:]
    x = out.runs(2, 4, [("› ", "input"), (text, "input")])
    out.put(x, 4, " ", "cursor")
    for number, line in enumerate(note):
        out.put(0, 7 + number, line, "dim")
    return out


# Talking about one item: its title and ask on top, the conversation about it in a drawer.

def talk_about(canvas, state, row, x, y, pane_w) -> None:
    item = row.item
    canvas.put(x, y, shorten(clean(item.get("title")) or clean(item.get("why")), pane_w)[0], "bright")
    ask = clean((item.get("research") or {}).get("brief") or item.get("why"))
    canvas.put(x, y + 1, shorten(ask, pane_w)[0], "soft")
    left, drawer = x - 2, y + 3
    canvas.fill(left, drawer, canvas.w - left, canvas.h - 1 - drawer, "drawer")
    canvas.put(left, drawer, "─" * (canvas.w - left), "drawer_r")
    canvas.put(left + 2, drawer, " TALK ABOUT %s " % ("IT" if state.gone else "#%d" % row.number), "drawer_a")
    shown = item_transcript(state, row, canvas.w - left).canvas()
    space = canvas.h - 3 - drawer
    limit = canvas.talk_scroll_limit = max(0, shown.h - space)
    blit(canvas, shown, left, drawer + 1, limit - min(state.talk_scroll, limit), space)
    input_line(canvas, state, x, "Ask about this item")
    pairs = [("↵", "send")]
    if state.talk_redraft == row.id:
        pairs.append(("r ↵", "respond with this draft"))
    keys(canvas, state, [("esc", "list")] if state.gone else pairs + [("esc", "back to the item")])


def item_transcript(state, row, lines_w) -> Lines:
    """The conversation about one item: you and Alfred, where Alfred looked, and each redraft
    the conversation made, framed as it stood then."""
    lines = Lines(lines_w, "drawer")
    text_w = lines_w - 12
    previous = None
    for who, value in state.item_talk.get(row.id, []):
        if who == "redraft":
            draft_frame(lines, value, "REDRAFT", indent=9,
                        styles=("drawer_box", "drawer_box_t", "drawer_d", "drawer_b"))
        elif who == "looked":
            lines.add([("%8s  " % "alfred", "drawer_a"), ("⋯ looked in %s" % value, "drawer_d")])
        else:
            if previous is not None and not (who == "alfred" and previous == "looked"):
                lines.blank()
            label = {"you": ("you", "drawer_d"), "alfred": ("alfred", "drawer_a"), "note": ("·", "drawer_d")}[who]
            if who == "alfred" and previous == "looked":
                label = ("", "drawer")
            style = {"you": "drawer_b", "alfred": "drawer", "note": "drawer_d"}[who]
            first = True
            for paragraph in clean_block(value).split("\n"):
                for line in wrap(paragraph, text_w) if paragraph else [""]:
                    lead = ("%8s  " % label[0], label[1]) if first else (" " * 10, style)
                    lines.add([lead] + linked(line, style, "drawer_l"))
                    first = False
        previous = who
    return lines


# Talking to Alfred from the list: the list stays above, the conversation in a drawer.

def talk(canvas, state) -> None:
    top(canvas, state, ("talk",))
    if state.rows:
        y = heading(canvas, state)
    else:
        canvas.put(2, 2, cut(state.wording.empty(), canvas.w - 4), "bright")
        y = 4
    room = max(0, min(len(state.rows), (canvas.h - 12) // 3))
    for row in state.rows[:room]:
        canvas.put(2, y, "●", row.urgency)
        canvas.runs(4, y, [("%2d" % row.number, "bright"), ("  %-6s" % row.time, "soft"),
                           ("%-8s" % cut(row.via, 7), "soft"), ("%-14s" % cut(row.who, 13), "bright"),
                           (shorten(row.summary, canvas.w - 39)[0], "text")])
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
    canvas.talk_scroll_limit = max(0, len(lines) - space)
    end = len(lines) - min(state.talk_scroll, canvas.talk_scroll_limit)
    shown = lines[max(0, end - space):end]
    y = drawer + 1
    for runs in shown:
        canvas.runs(0, y, runs)
        y += 1
    input_line(canvas, state, 2, "Ask Alfred anything")
    keys(canvas, state, [("y ↵", "run it"), ("n ↵", "no"), ("esc", "close talk")] if state.proposal else
         [("↵", "send"), ("esc", "close talk")])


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
                out.append([lead] + linked(line, style, "drawer_l"))
                first = False
        out.append([])
    if state.proposal:
        out.append([(" " * 12, "drawer"), ("SETUP CHANGE", "drawer_a")])
        for line in wrap(clean(state.proposal.command), text_w):
            out.append([(" " * 12, "drawer"), (line, "drawer_b")])
        out.append([(" " * 12, "drawer"), (" y ↵ ", "drawer_cap"), (" run it   ", "drawer_capt"),
                    (" n ↵ ", "drawer_cap"), (" no", "drawer_capt")])
    return out


def input_line(canvas, state, left, hint) -> None:
    y = canvas.h - 2
    canvas.fill(left, y, canvas.w - left - 2, 1, "input")
    room = canvas.w - left - 8
    text = state.talk_input
    while width(text) > room:
        text = text[1:]
    x = canvas.runs(left + 1, y, [("› ", "input"), (text, "input")])
    canvas.put(x, y, " ", "cursor")
    if not state.talk_input:
        if state.proposal and state.screen == "talk":
            hint = "y and enter runs this setup change, n and enter declines it"
        elif not state.session_ready():
            hint = state.session_note()
        canvas.put(x + 2, y, cut(hint, canvas.w - x - 6), "placeholder")
