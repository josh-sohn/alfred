"""The app's state, and what each key and each event changes. No curses here: terminal.py feeds
keys in and draws what views.draw makes of this state, so the whole flow is testable.

Screens: "list" (the checklist, or the quiet city when nothing is open), "calendar" (the second
tab: the dates ahead, by connection), "settings" (the third: every connection, watched or off,
with its lists, and the general settings), "setting_edit" (typing a setting or a list's new
entry), "item" (one item with the list as a rail), "respond", "change", "talk_item" (talking
about the open item) and "talk". On an item, e shows or hides the earlier messages of its
thread, and a acknowledges it and opens the next one, however it was opened. Enter opens the
highlighted item, and so does a click on it; s turns the checklist's order round (newest or
oldest first); space goes through them one by one from the first, opening the next by itself
after each action; n skips ahead; on an open item ↑ and ↓ open the one before or after it, and
a click on one in the rail opens that one; esc goes back to the tab the item was opened from.
On the calendar, enter or a click opens a date's item while it is on the checklist, else its
link. tab goes round the three tabs; c, or a click on refresh in the top bar, refreshes the
whole list and its dates. Page up and down and the mouse wheel scroll the pane that holds more
than it shows, and so do ↑ and ↓ wherever they do not move between items. A key is the
person's yes for exactly what the screen shows: the action gets the item as it was drawn, and
refuses if it changed since; in a pane too small to draw, only q acts. In a text box ("change",
"talk", "talk_item" and "setting_edit") every character is text, and only esc, enter or a click
on another item leaves it: an event never moves the person off one. Each change on the settings
tab is one `alfred setup` command, run on its key, exactly as the person would run it.
"""

from __future__ import annotations

import copy
import os
import queue
import time

from alfred import config as config_mod
from alfred import desktop, herdr, merge, redraft, session, setup
from alfred.app import actions, art, model, views
from alfred.state import Store, iso, now_utc

TRANSCRIPT_LIMIT = 200
PRINTABLE_LIMIT = 2000
ANSWER_SECONDS = 1.0  # a y or n sooner than this after a question shows was typed before it
WHEEL_LINES = 3  # how far one turn of the mouse wheel scrolls


def typed(text, key) -> str:
    """text with one more key typed into it, if it is a character."""
    key = " " if key == "space" else key
    if len(key) == 1 and key.isprintable() and len(text) < PRINTABLE_LIMIT:
        return text + key
    return text


def unused_result(said) -> list:
    """Of what Alfred's hooks said in a turn, the lines saying its result was rejected or held."""
    return [line for line in said if line.startswith((session.RESULT_REJECTED, session.HELD_WAITS))]


class Effects:
    """The side effects the app's keys have, replaceable in tests."""

    copy = staticmethod(desktop.copy_to_clipboard)
    open = staticmethod(desktop.open_link)
    send = staticmethod(actions.send_for_you)
    create = staticmethod(actions.create_mail_draft)
    fresh = staticmethod(actions.fresh_draft)
    refresh = staticmethod(actions.refresh)


class App:
    def __init__(self, paths, cfg, conversation=None, reporter=None, popup=False, effects=Effects,
                 now=now_utc, events=None):
        self.paths = paths
        self.cfg = cfg
        self.store = Store(paths)
        self.conversation = conversation
        self.reporter = reporter or herdr.Herdr(env={})
        self.popup = popup
        self.effects = effects
        self.now_fn = now
        self.now = now()
        self.events = events or queue.Queue()
        self.wording = model.Wording.load(paths, cfg.name)
        self.rows = []
        self.cursor = 0
        self.screen = "list"
        self.back_to = "list"  # where esc from talk goes
        self.home = "list"  # the tab the open item was opened from, where esc goes back to
        self.open_id = None
        self.gone = None  # the open item's row, once it left the list while the person types about it
        self.walk = False
        self.newest_first = True  # the checklist's order: by when each message was sent
        self.scroll = 0
        self.note = ""
        self.talk_input = ""
        self.talk_top = None  # the talk drawer's first line while scrolled back; None follows the newest
        self.talk_limit = 0  # the talk drawer's first line when it shows the newest, when last drawn
        self.page = 1  # how many rows the pane that scrolls showed, when last drawn
        self.targets = []  # what a click does where, when last drawn: see views.draw
        self.transcript = []
        self.item_talk = {}  # item id -> what you and Alfred said about it: (who, text or item)
        self.talking = None  # the turn about an item that is running: see talk_about
        self.talk_redraft = None  # the item whose draft the talk about it last changed
        self.streaming = None  # the transcript entry Alfred's reply is being written into
        self.said = []  # what Alfred's hooks said during the running turn
        self.proposal = None
        self.proposals = []
        self.answered = []  # what became of each setup change, for the session
        self.toast = None  # (text, "ok" | "warn", the command it ran or None, the row it names or None)
        self.confirm = None  # (question, label, action, item id) waiting for y or n
        self.asked_at = 0.0  # when the question waiting for y or n showed
        self.worker = None
        self.redrafting = None  # (item id, the draft as shown before) while the session redrafts
        self.exited = None  # why the session ended, once it has
        self.watching = conversation is not None
        self.witty_turn = 0
        self._count = None
        self.calendar = []  # the calendar tab: (a connection's title, its model.DateRow) per group
        self.date_key = None  # the key of the date under the cursor
        self.connections = []  # the settings tab's connections, and its lines
        self.settings_lines = []
        self.opened = set()  # the connections whose lists show
        self.setting_key = None  # the key of the settings line under the cursor
        self.editing = None  # what the settings text box sets: ("hours",), ("name",) or ("add", source, list)
        self.edit_text = ""
        self.earlier = False  # whether the open item shows the earlier messages of its thread
        self.aspect = art.CELL_ASPECT  # a terminal cell's width over its height; terminal.py sets it
        self.grid = art.grid_for(os.environ)  # the block characters the pictures are drawn with
        self.too_small = False  # the pane, when last drawn: nothing but a line saying so shows
        self.refreshed_at = None  # when the last refresh, check or session turn finished
        self.reload()

    # What the views read.

    @property
    def watched_titles(self):
        return model.watched_titles(self.cfg)

    def clock(self) -> str:
        return self.now.astimezone().strftime("%H:%M")

    def count_line(self, fits=None) -> str:
        return self.wording.count_line(len(self.rows), self.witty_turn, fits)

    def open_row(self):
        return next((row for row in self.rows if row.id == self.open_id), self.gone)

    def activity(self):
        if self.worker is not None:
            return self.worker.label
        if self.conversation is not None and self.conversation.busy:
            return "Alfred is redrafting" if self.redrafting else "Alfred is reading"
        return None

    def session_ready(self) -> bool:
        return self.conversation is not None and self.exited is None

    def session_note(self) -> str:
        if self.conversation is None:
            return "Talk to Alfred in the pane where it runs."
        return "Alfred's session has ended. Quit (q) and run alfred start to talk again."

    def render(self, cols, rows):
        self.now = self.now_fn()
        canvas = views.draw(self, cols, rows)
        self.too_small = canvas.too_small
        self.scroll = min(self.scroll, canvas.scroll_limit)
        self.talk_limit = canvas.talk_limit
        if self.talk_top is not None and self.talk_top >= self.talk_limit:
            self.talk_top = None
        self.page = canvas.page
        self.targets = canvas.targets
        return canvas

    # The list.

    def reload(self) -> None:
        """Redraw from Alfred's list: the rows, in the order chosen."""
        doc = self.store.load_items()
        if merge.housekeeping(doc, now_utc()):
            self.store.update_items(lambda d: merge.housekeeping(d, now_utc()))
            doc = self.store.load_items()
        at = self.rows[self.cursor].id if self.rows and self.cursor < len(self.rows) else None
        open_row = self.open_row()
        self.rows = model.rows(doc, self.now, self.newest_first)
        ids = [row.id for row in self.rows]
        self.cursor = ids.index(at) if at in ids else min(self.cursor, max(0, len(self.rows) - 1))
        if len(self.rows) != self._count:
            if self._count is not None and self.rows:
                self.witty_turn += 1  # a new count line each time the count changes, never in between
            self._count = len(self.rows)
        if self.open_id in ids:
            self.gone = None
        elif self.screen in ("change", "talk_item"):
            if self.gone is None:
                self.say("This item has left the list. Press esc to go back.", "warn")
            self.gone = open_row
            self.talk_redraft = None
        elif self.open_id is not None:
            self.open_id = None
            if self.screen in ("item", "respond"):
                self.back_to_tab()
        self.connections = model.connections(self.paths, self.cfg, self.now)
        self.refreshed_at = self.store.load_status().get("last_success_at")
        self.relayout()
        before = [row.key for row in self.date_rows()]
        self.calendar = model.calendar(doc, self.connections, self.rows, self.now)
        self.date_key = model.kept_cursor(before, [row.key for row in self.date_rows()], self.date_key)
        self.report()

    def relayout(self) -> None:
        """The settings lines again, the cursor on the same line (a mode change moves a
        connection), or where it was when that line went."""
        before = [line.key for line in self.settings_lines if line.selectable]
        self.settings_lines = model.settings_lines(self.connections, self.opened, self.cfg)
        self.setting_key = model.kept_cursor(
            before, [line.key for line in self.settings_lines if line.selectable], self.setting_key)

    def date_rows(self) -> list:
        return [row for _, group in self.calendar for row in group]

    def date_row(self):
        """The date under the cursor on the calendar."""
        return next((row for row in self.date_rows() if row.key == self.date_key), None)

    def setting(self):
        """The settings line under the cursor."""
        return next((line for line in self.settings_lines if line.key == self.setting_key), None)

    def report(self) -> None:
        busy = self.activity() is not None
        self.reporter.report(herdr.state(len(self.rows), busy), herdr.label(len(self.rows)))

    def say(self, text, kind="ok", command=None, about=None) -> None:
        """Show a line until the next key; about is the row it names, for a person not on it."""
        self.toast = (text, kind, command, about)

    def toast_text(self) -> str:
        """The line as drawn: one that names an item starts with its sender and, while it is on
        the list, its number there now."""
        text, _, _, about = self.toast
        if about is None:
            return text
        number = next((row.number for row in self.rows if row.id == about.id), None)
        return "%s%s: %s" % (about.who, "" if number is None else ", #%d" % number, text)

    # Keys. Each returns False to quit.

    def key(self, key) -> bool:
        if key == "resize":
            return True
        typing = self.typing()
        if self.too_small:
            return key != "q" or typing
        if self.confirm is not None and not typing:
            question, label, action, item_id = self.confirm
            if key == "esc" or (key in ("y", "n") and self.answerable()):
                if key != "y" or self.run(label, item_id, action):
                    self.confirm = None
            return True
        self.toast = None
        handler = {"list": self._list_key, "calendar": self._calendar_key, "settings": self._settings_key,
                   "setting_edit": self._setting_edit_key, "item": self._item_key,
                   "respond": self._respond_key, "change": self._change_key, "talk": self._talk_key,
                   "talk_item": self._talk_item_key}[self.screen]
        if self.gone is not None and key in ("esc", "enter"):
            handler = self._gone_key
        result = handler(key)
        if typing and not self.typing():
            self.asked_at = time.monotonic()  # a question that waited for the text box shows now
        self.report()
        return result is not False

    def typing(self) -> bool:
        """Whether the person is in a text box: then every character is text of theirs."""
        return self.screen in views.TEXT_SCREENS

    def answerable(self) -> bool:
        return time.monotonic() - self.asked_at >= ANSWER_SECONDS

    def _list_key(self, key):
        if key == "q":
            return False
        if key in ("up", "down") and self.rows:
            self.cursor = max(0, min(len(self.rows) - 1, self.cursor + (1 if key == "down" else -1)))
        elif key == "enter" and self.rows:
            self.open_from("list", self.rows[self.cursor].id)
        elif key == "space" and self.rows:
            self.open_from("list", self.rows[0].id, walk=True)
        elif key == "t":
            self.open_talk()
        elif key == "s":
            self.newest_first = not self.newest_first
            self.reload()
        elif key == "c":
            self.start_refresh()
        elif key == "tab":
            self.screen = "calendar"
        return True

    def click(self, x, y) -> None:
        """A click at column x, row y: on an item in the checklist or the rail, it opens that
        item, as enter does; on the order of the list, a date or a settings line, it does what
        that one's key does; on refresh, it refreshes; anywhere else, and while a question waits,
        nothing."""
        if self.too_small or (self.confirm is not None and not self.typing()):
            return
        hit = next((what for left, top, w, h, what in self.targets
                    if left <= x < left + w and top <= y < top + h), None)
        if hit is None:
            return
        kind, value = hit
        if kind != "open" and self.typing():
            return  # in a text box a key is text: only an item, clicked, takes the person off it
        if kind == "key":
            self.key(value)
        elif kind == "refresh":
            self.toast = None
            self.start_refresh()
            self.report()
        elif kind == "line":
            self.setting_key = value
            if self.setting().kind in ("connection", "general"):
                self.key("enter")
        elif kind == "date":
            self.date_key = value
            self.key("enter")
        else:
            typing = self.typing()
            self.toast = None
            if self.screen == "list":
                self.open_from("list", value)
            else:
                self.open(value)
            if typing:
                self.asked_at = time.monotonic()
            self.report()

    # The calendar tab: the dates ahead, each opening its item or its link.

    def _calendar_key(self, key):
        if key == "q":
            return False
        row = self.date_row()
        if key == "tab":
            self.screen = "settings"
        elif key == "esc":
            self.screen = "list"
        elif key == "t":
            self.open_talk()
        elif key == "c":
            self.start_refresh()
        elif row is None:
            pass
        elif key in ("up", "down", "wheelup", "wheeldown"):
            keys = [each.key for each in self.date_rows()]
            step = 1 if key in ("down", "wheeldown") else -1
            self.date_key = keys[max(0, min(len(keys) - 1, keys.index(row.key) + step))]
        elif key == "enter" and row.row is not None:
            self.open_from("calendar", row.row.id)
        elif key in ("enter", "o") and not self.effects.open(row.link):
            self.say("This date has no link to open.", "warn")
        return True

    # The settings tab: each change is one `alfred setup` command, run on its key.

    def _settings_key(self, key):
        if key == "q":
            return False
        line = self.setting()
        if key in ("tab", "esc"):
            self.screen = "list"
        elif key == "t":
            self.open_talk()
        elif line is None:
            pass
        elif key in ("up", "down", "wheelup", "wheeldown"):
            keys = [each.key for each in self.settings_lines if each.selectable]
            step = 1 if key in ("down", "wheeldown") else -1
            self.setting_key = keys[max(0, min(len(keys) - 1, keys.index(line.key) + step))]
        elif line.kind == "connection":
            self._connection_key(line.connection, key)
        elif line.kind in ("entry", "empty") and key == "a":
            self.edit_setting(("add", line.connection.name, line.list_kind))
        elif line.kind == "entry" and key == "d":
            self.run_setup([line.list_kind, line.connection.name, setup.entry_name(line.entry), "--remove"])
        elif line.kind == "general" and key == "enter":
            self.edit_setting((line.key[1],), " ".join(model.hours(self.cfg).rsplit(", ", 1))
                              if line.key[1] == "hours" else self.cfg.name)
        return True

    def _connection_key(self, row, key) -> None:
        if row.source is None:
            if key in ("enter", "left", "right"):
                self.say("Alfred cannot read %s yet: it has no source for it." % row.title, "warn")
        elif key == "enter":
            self.opened ^= {row.name}
            self.relayout()
        elif key in ("left", "right"):
            at = row.modes.index(row.mode) if row.mode in row.modes else 0
            to = at + (1 if key == "right" else -1)
            if 0 <= to < len(row.modes):
                self.set_source(row, ["--mode", row.modes[to]])
        elif key in ("-", "+", "="):
            if row.mode != config_mod.WATCHED:
                self.say("%s is not watched, so it has no interval. Press ← to watch it." % row.title, "warn")
                return
            minutes = model.step(row.interval, key != "-")
            if minutes != row.interval:
                self.set_source(row, ["--interval", str(minutes)])

    def edit_setting(self, editing, text="") -> None:
        self.editing = editing
        self.edit_text = text or ""
        self.screen = "setting_edit"

    def _setting_edit_key(self, key):
        if key == "esc":
            self.screen = "settings"
        elif key == "enter":
            if self.save_setting():
                self.screen = "settings"
        elif key == "backspace":
            self.edit_text = self.edit_text[:-1]
        elif key == "clear":
            self.edit_text = ""
        else:
            self.edit_text = typed(self.edit_text, key)
        return True

    def save_setting(self) -> bool:
        """Run the setup command for what the text box holds; False, with why, when it did not."""
        text = " ".join(self.edit_text.split())
        if not text:
            self.say("Type it first, then press enter.", "warn")
            return False
        what = self.editing
        if what[0] == "hours":
            days, _, hours = text.rpartition(" ")
            days = ",".join(days.replace(",", " ").split())
            words = ["hours"] + (["--days", days] if days else []) + ["--hours", hours]
        elif what[0] == "name":
            words = ["name", text]
        else:
            words = [what[2], what[1], text]
        return self.run_setup(words)

    def run_setup(self, words, done=None) -> bool:
        """Run `alfred setup <words>`, exactly as the person would, and say what it did."""
        try:
            change = setup.proposal(words)
        except ValueError as exc:
            self.say("Not changed: %s." % exc, "warn")
            return False
        said = []
        if setup.run(self.paths, change.args, out=said.append) != 0:
            self.say(" ".join(said) or "Not changed.", "warn", change.command)
            return False
        self.cfg = config_mod.load(self.paths.config_file)
        self.wording = model.Wording.load(self.paths, self.cfg.name)
        self.reload()
        self.say(done() if done else " ".join(said), "ok", change.command)
        return True

    def set_source(self, row, words) -> None:
        """Change a connection's mode or interval and say what it means for when Alfred looks."""
        def done():
            now = next((c for c in self.connections if c.name == row.name), None)
            if now is None or now.mode != config_mod.WATCHED:
                return "%s is not watched now.%s" % (row.title, " I still look things up in it when an item "
                                                                "needs it." if row.source.can_look_up else "")
            when = {"now": "Next look now.", "off hours": "Next look when the watching hours start."}.get(
                now.next, "Next look at %s." % now.next)
            return "%s is now looked at every %s. %s" % (row.title, model.every(now.interval), when)
        self.run_setup(["source", row.name] + words, done)

    def open_from(self, tab, item_id, walk=False) -> None:
        """Open an item from a tab, alone or going through them one by one (walk); esc, or the
        end of the walk, comes back to that tab."""
        self.home = tab
        self.walk = walk
        self.open(item_id)

    def open(self, item_id, screen="item") -> None:
        self.open_id = item_id
        self.gone = None
        self.screen = screen
        self.scroll = 0
        self.earlier = False
        self.cursor = next((i for i, row in enumerate(self.rows) if row.id == item_id), self.cursor)
        self.store.update_items(lambda doc: merge.mark_told(doc, item_id, iso(now_utc())))

    def back_to_tab(self) -> None:
        """Leave the open item for the tab it was opened from."""
        self.screen = self.home
        self.walk = False
        self.open_id = None
        self.gone = None

    def scroll_step(self, key, arrows=True):
        """How many lines key scrolls a pane by, up when less than 0; None for a key that does
        not scroll, as ↑ and ↓ do not where they move between items (arrows False)."""
        page = max(1, self.page - 2)
        steps = {"pgup": -page, "pgdn": page, "wheelup": -WHEEL_LINES, "wheeldown": WHEEL_LINES}
        if arrows:
            steps.update(up=-1, down=1)
        return steps.get(key)

    def _scroll(self, key, arrows=True) -> bool:
        step = self.scroll_step(key, arrows)
        if step is None:
            return False
        self.scroll = max(0, self.scroll + step)
        return True

    def _talk_scroll(self, key) -> bool:
        """Scroll the talk drawer; scrolled to its newest line, it follows new lines again."""
        if key == "end":
            self.talk_top = None
            return True
        step = self.scroll_step(key)
        if step is None:
            return False
        top = max(0, (self.talk_limit if self.talk_top is None else self.talk_top) + step)
        self.talk_top = None if top >= self.talk_limit else top
        return True

    def step_to(self, row, step) -> None:
        """Open the item step places from row on the checklist, if there is one; the item left
        stays as it was."""
        if row not in self.rows:
            return
        to = self.rows.index(row) + step
        if 0 <= to < len(self.rows):
            self.open(self.rows[to].id)

    def _item_key(self, key):
        row = self.open_row()
        if key == "esc" or row is None:
            self.back_to_tab()
        elif key in ("up", "down"):
            self.step_to(row, 1 if key == "down" else -1)
        elif self._scroll(key, arrows=False):
            pass
        elif key == "a":
            self.after(actions.acknowledge(self.store, row.item), row, onward=True)
        elif key == "r":
            self.screen = "respond"
            self.scroll = 0
        elif key == "n":
            self.next_after(row)
        elif key == "space":
            self._scroll("pgdn")
        elif key == "e" and model.shown_messages(row.item)[1]:
            self.earlier = not self.earlier
        elif key == "s":
            self.newest_first = not self.newest_first
            self.reload()
        elif key == "o":
            if not self.effects.open(row.item.get("link", "")):
                self.say("This item has no link to open.", "warn")
        elif key == "t":
            self.screen = "talk_item"
            self.talk_top = None
        elif key == "q":
            return False
        return True

    def _respond_key(self, key):
        row = self.open_row()
        if key == "esc" or row is None:
            if row is None:
                self.back_to_tab()
            else:
                self.screen = "item"
            self.talk_redraft = None
            return True
        if self._scroll(key):
            return True
        choices = {option[0] for option in model.respond_options(row.item)}
        if key not in choices:
            return True
        if self.worker is not None and self.worker.item_id == row.id:
            self.say("Still working on this one: %s." % self.worker.label, "warn")
            return True
        if self.redrafting and self.redrafting[0] == row.id:
            self.say("Alfred is still redrafting; the new text will show here first.", "warn")
            return True
        if self.redrafting and key == "2":
            self.say("Alfred is still redrafting another draft; change this one once that shows.", "warn")
            return True
        if key == "2":
            self.screen = "change"
            self.note = ""
        elif key == "3":
            self.after(actions.myself(self.store, row.item, self.effects.copy, self.effects.open), row)
        else:
            self.respond_one(row)
        return True

    def respond_one(self, row) -> None:
        """Option 1: send the chat reply, create the mail draft, or keep the one in the mailbox,
        exactly as the screen shows it."""
        shown = copy.deepcopy(row.item)
        draft = shown.get("draft") or {}
        if merge.sends(draft):
            self.run("sending to %s" % row.via, row.id,
                     lambda cancel: self.effects.send(self.paths, self.cfg, shown, cancel))
        elif draft.get("gmail_draft_id"):
            self.after(actions.keep_mail_draft(self.store, row.item), row)
        else:
            self.run("creating the draft in %s" % row.via, row.id,
                     lambda cancel: self.effects.create(self.paths, self.cfg, shown, cancel))

    def _change_key(self, key):
        if key == "esc":
            self.screen = "respond"
        elif key == "enter":
            self.change(self.open_row())
        elif key == "backspace":
            self.note = self.note[:-1]
        elif key == "clear":
            self.note = ""
        else:
            self.note = typed(self.note, key)
        return True

    def _gone_key(self, key):
        """Esc or enter in a text box about an item that has left the list."""
        self.back_to_tab()
        if key == "enter":
            self.say("That item has left the list, so what you typed went nowhere.", "warn")
        return True

    def change(self, row) -> None:
        """Change the message: the session redrafts with the note, unless the draft is already in
        the mailbox or there is no session; then Alfred's own fresh-draft step does it."""
        note = " ".join(self.note.split())
        if not note:
            self.say("Say what should change, then press enter.", "warn")
            return
        draft = row.item.get("draft") or {}
        if draft.get("gmail_draft_id") or not self.session_ready():
            item = copy.deepcopy(row.item)
            if not self.run("writing a fresh draft", row.id,
                            lambda cancel: self.effects.fresh(self.paths, self.cfg, item, note, cancel)):
                return
        else:
            self.redrafting = (row.id, redraft.shown_mail(row.item))
            self.conversation.send("change", "Alfred app: change the draft for %s (%s): %s" % (
                row.id, row.item["key"], note))
            self.say("Alfred is redrafting with your note; the new text shows here before anything goes.")
        self.screen = "respond"
        self.talk_redraft = None  # the draft is the person's note's now, not the talk's

    def next_after(self, row) -> None:
        """Skip ahead to the next item on the list, or back to the list after the last."""
        index = self.rows.index(row)
        if index + 1 < len(self.rows):
            self.open(self.rows[index + 1].id)
        else:
            self.back_to_tab()

    # Talking.

    def open_talk(self) -> None:
        if self.screen != "talk":
            self.back_to = self.screen
        self.screen = "talk"
        self.talk_top = None
        if self.proposal is not None:
            self.asked_at = time.monotonic()

    def _talk_key(self, key):
        if key == "esc":
            self.screen = self.back_to if (self.back_to in views.TABS or self.open_row()) else self.home
        elif self._talk_scroll(key):
            pass
        elif key == "enter":
            self.send_talk()
        elif key == "backspace":
            self.talk_input = self.talk_input[:-1]
        elif key == "clear":
            self.talk_input = ""
        else:
            self.talk_input = typed(self.talk_input, key)
        return True

    def send_talk(self) -> None:
        text = " ".join(self.talk_input.split())
        if not text:
            return
        if self.proposal is not None and text in ("y", "n"):
            self.talk_input = ""
            if self.answerable():
                self.decide(text == "y")
            else:
                self.say("A new change is showing. Type y or n again.", "warn")
            return
        if not self.session_ready():
            self.say(self.session_note(), "warn")
            return
        self.talk_input = ""
        self.talk_top = None
        self.add("you", text)
        self.conversation.send("person", text)

    # Talking about the open item: its own conversation, under the item.

    def _talk_item_key(self, key):
        row = self.open_row()
        if key == "esc":
            self.screen = "item"
        elif self._talk_scroll(key):
            pass
        elif key == "enter" and self.talk_redraft == row.id and self.talk_input.strip() == "r":
            self.talk_input = ""
            self.screen = "respond"
            self.scroll = 0
        elif key == "enter":
            self.talk_about(row)
        elif key == "backspace":
            self.talk_input = self.talk_input[:-1]
        elif key == "clear":
            self.talk_input = ""
        else:
            self.talk_input = typed(self.talk_input, key)
        return True

    def talk_about(self, row) -> None:
        """Ask Alfred about the open item: the session researches it, answers, and may redraft."""
        text = " ".join(self.talk_input.split())
        if not text:
            return
        if not self.session_ready():
            self.say(self.session_note(), "warn")
            return
        if self.talking is not None:
            self.say("Alfred is still answering about #%d." % self.talking["number"], "warn")
            return
        self.talk_input = ""
        self.talk_top = None
        self.item_says(row.id, "you", text)
        self.talking = {"id": row.id, "number": row.number, "tools": [], "looked": None, "reply": None,
                        "before": redraft.shown_mail(row.item)}
        self.conversation.send("item", "Alfred app: talk about item %s (%s), #%d on the checklist: %s" % (
            row.id, row.item["key"], row.number, text))

    def item_says(self, item_id, who, value) -> int:
        said = self.item_talk.setdefault(item_id, [])
        said.append((who, value))
        if self.talking is None:
            del said[:-TRANSCRIPT_LIMIT]
        return len(said) - 1

    def add(self, who, text) -> None:
        self.transcript.append((who, text))
        if self.streaming is None:
            del self.transcript[:-TRANSCRIPT_LIMIT]

    # Setup changes the session proposed, each run only on y.

    def decide(self, yes) -> None:
        proposal = self.proposal
        if yes:
            said = []
            code = setup.run(self.paths, proposal.args, out=said.append)
            outcome = "ran `%s`%s: %s" % (proposal.command, "" if code == 0 else " (refused)",
                                          " ".join(said))
            self.add("note", ("Done: " if code == 0 else "Not changed: ") + " ".join(said))
            self.cfg = config_mod.load(self.paths.config_file)
            self.wording = model.Wording.load(self.paths, self.cfg.name)
            self.reload()
        else:
            outcome = "declined `%s`" % proposal.command
            self.add("note", "Declined: %s" % proposal.command)
        self.answered.append(outcome)
        self.proposal = self.proposals.pop(0) if self.proposals else None
        self.asked_at = time.monotonic()
        if self.proposal is None and self.session_ready():
            self.conversation.send("setup", "Alfred app: setup changes: %s." % "; ".join(self.answered))
            self.answered = []

    def take_proposals(self) -> None:
        found, problems = setup.read_proposals(self.paths.session_work / "out" / "setup.json")
        for problem in problems:
            self.add("note", "A setup change Alfred proposed was not shown: %s" % problem)
        if problems and not found and self.session_ready():
            self.conversation.send("setup", "Alfred app: setup changes: none shown; %s." % "; ".join(problems))
        if found:
            self.proposals.extend(found)
            if self.proposal is None:
                self.proposal = self.proposals.pop(0)
                self.asked_at = time.monotonic()
            if self.screen == "talk" or not self.typing():
                self.open_talk()
            else:
                self.say("Alfred proposes a setup change; it waits in talk for your y or n.", "warn")

    # Background work: one action at a time.

    def run(self, label, item_id, action) -> bool:
        """Start an action. False, with a line saying so, when another one is running."""
        if self.worker is not None:
            self.say("Wait a moment: %s." % self.worker.label, "warn")
            return False
        self.worker = actions.Worker(label, item_id, action, self.events.put)
        self.worker.start()
        return True

    def start_refresh(self) -> None:
        if self.worker is not None:
            self.say("Wait a moment: %s." % self.worker.label, "warn")
            return
        self.say("Refreshing the last %d days of every watched source, and every open item."
                 % self.cfg.max_lookback_days)
        self.run("refreshing", None, lambda cancel: self.effects.refresh(self.paths, self.cfg, cancel))

    def after(self, done, row, onward=False) -> None:
        """After an action on row's item: it left the list, or must be shown again, or stays. A
        person in a text box, or on another item, stays where they are. Once it left, the next
        item opens if onward or in the walk-through, else the list shows."""
        position = self.rows.index(row)
        here = self.open_id == row.id and self.screen in views.ITEM_SCREENS
        self.reload()
        self.say(done.message, "ok" if done.ok else "warn", about=None if here else row)
        if not here or self.typing():
            return
        if done.changed and self.open_row() is not None:
            self.open(row.id, "respond")
        if not done.closed:
            return
        if (onward or self.walk) and self.rows:  # the next open item, or one skipped earlier
            self.open(self.rows[position if position < len(self.rows) else 0].id)
            return
        self.back_to_tab()
        self.cursor = min(position, max(0, len(self.rows) - 1))

    # Events from the session, the watcher and the workers.

    def pump(self, block_seconds=0.0) -> bool:
        """Handle every event waiting, waiting up to block_seconds for the first. True if any."""
        handled = False
        timeout = block_seconds
        while True:
            try:
                event = self.events.get(timeout=timeout) if timeout else self.events.get_nowait()
            except queue.Empty:
                break
            timeout = 0
            handled = True
            self.handle(event)
        if handled:
            self.report()
        return handled

    def handle(self, event) -> None:
        name, value = event
        if name in ("text", "tool") and value[0] == "item" and self.talking is not None:
            self.item_event(name, value[1])
        elif name == "text":
            if self.streaming is not None:
                who, text = self.transcript[self.streaming]
                self.transcript[self.streaming] = (who, text + value[1])
            elif value[1].strip():
                self.add("alfred", value[1].lstrip("\n"))
                self.streaming = len(self.transcript) - 1
        elif name == "said":
            self.said.append(value)
        elif name == "turn_end":
            self.turn_end(*value)
        elif name == "exited":
            self.exited = value or "it stopped"
            self.watching = False
            self.redrafting = None
            self.talking = None
            self.streaming = None
            self.say("Alfred's session ended: %s" % self.exited, "warn")
        elif name == "watch_news":
            self.add("note", value.replace("Alfred watcher: ", "").split(". Read")[0])
            if self.session_ready():
                self.conversation.send("watcher", value)
        elif name == "watch_error":
            self.say(value, "warn")
            if "does not watch" in value:
                self.watching = False
        elif name == "watched":
            self.reload()  # the looks' table, and any turn the watcher merged once a check ended
        elif name == "action_done":
            worker, done = value
            self.worker = None
            row = next((r for r in self.rows if r.id == worker.item_id), None)
            if done.offer is not None:
                question, label, action = done.offer
                if row is not None:
                    question = "#%d: %s" % (row.number, question)
                self.confirm = (question, label, action, worker.item_id)
                self.asked_at = time.monotonic()
                self.say(done.message, "warn", about=row if self.typing() else None)
                return
            if row is None:
                self.reload()
                self.say(done.message, "ok" if done.ok else "warn")
            else:
                self.after(done, row)

    def item_event(self, name, value) -> None:
        """Alfred's reply about an item as it streams, under a line saying where it looked."""
        turn = self.talking
        said = self.item_talk.setdefault(turn["id"], [])
        if name == "tool":
            turn["tools"].append(value)
            where = model.looked_in(turn["tools"])
            if not where:
                return
            if turn["looked"] is not None and turn["looked"] < len(said) and said[turn["looked"]][0] == "looked":
                said[turn["looked"]] = ("looked", where)
            else:
                turn["looked"] = self.item_says(turn["id"], "looked", where)
                turn["reply"] = None
            return
        if turn["reply"] is not None:
            who, text = said[turn["reply"]]
            said[turn["reply"]] = (who, text + value)
        elif value.strip():
            turn["reply"] = self.item_says(turn["id"], "alfred", value.lstrip("\n"))

    def item_turn_end(self, ok, text) -> None:
        turn, self.talking = self.talking, None
        if turn["reply"] is None and text:
            self.item_says(turn["id"], "alfred", text)
        said, self.said = self.said, []
        self.reload()
        if not ok:
            self.item_says(turn["id"], "note", "Alfred could not finish that: %s" % (
                text or "the turn failed")[:200])
        row = next((r for r in self.rows if r.id == turn["id"]), None)
        if row is not None and redraft.shown_mail(row.item) != turn["before"]:
            self.item_says(turn["id"], "redraft", copy.deepcopy(row.item))
            self.talk_redraft = row.id
        else:
            for line in unused_result(said):
                self.item_says(turn["id"], "note", line)
        self.take_proposals()

    def turn_end(self, kind, ok, text) -> None:
        if kind == "item" and self.talking is not None:
            self.item_turn_end(ok, text)
            return
        if self.streaming is None and text:
            self.add("alfred", text)
        self.streaming = None
        said, self.said = self.said, []
        for line in said:
            self.add("note", line)
        self.reload()
        if not ok:
            self.say("Alfred could not finish that: %s" % (text or "the turn failed")[:200], "warn")
        elif kind == "change":
            self.redrafted(" ".join(unused_result(said)) or text)
        elif kind in ("start", "watcher") and self.screen != "talk":
            line = (text.strip().split("\n") or [""])[0] or (said[-1] if said else "")
            if line:
                self.say(line)
        if kind == "change":
            self.redrafting = None
        self.take_proposals()

    def redrafted(self, why) -> None:
        """The session's redraft turn ended: show the new draft, or why there is none."""
        if not self.redrafting:
            return
        item_id, before = self.redrafting
        row = next((r for r in self.rows if r.id == item_id), None)
        if row is None:
            self.say("That item left the list while Alfred redrafted it.", "warn")
            return
        if redraft.shown_mail(row.item) == before:
            self.say("The draft did not change. %s" % why.strip().split("\n")[0], "warn")
            return
        if self.screen in ("respond", "item") and self.open_id == item_id:
            self.screen = "respond"
            self.scroll = 0
        self.say("Here is the new draft, sir. Nothing has gone anywhere.")

    def shutdown(self) -> None:
        """Stop what runs in the background; the caller closes the session and the watcher."""
        if self.worker is not None:
            self.worker.stop()
