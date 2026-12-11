"""The app's state, and what each key and each event changes. No curses here: terminal.py feeds
keys in and draws what views.draw makes of this state, so the whole flow is testable.

Screens: "list" (the checklist, or the quiet city when nothing is open), "item" (one item with
the list as a rail), "respond", "change" and "talk". Enter opens the highlighted item; space
goes through them one by one from the first, opening the next by itself after each action; n
skips ahead; esc goes back to the checklist. A key is the person's yes for exactly what the
screen shows: the action gets the item as it was drawn, and refuses if it changed since.
"""

from __future__ import annotations

import copy
import queue

from alfred import config as config_mod
from alfred import desktop, herdr, merge, setup
from alfred.app import actions, model, views
from alfred.state import Store, iso, now_utc

TRANSCRIPT_LIMIT = 200
PRINTABLE_LIMIT = 2000


def typed(text, key) -> str:
    """text with one more key typed into it, if it is a character."""
    key = " " if key == "space" else key
    if len(key) == 1 and key.isprintable() and len(text) < PRINTABLE_LIMIT:
        return text + key
    return text


class Effects:
    """The side effects the app's keys have, replaceable in tests."""

    copy = staticmethod(desktop.copy_to_clipboard)
    open = staticmethod(desktop.open_link)
    send = staticmethod(actions.send_for_you)
    create = staticmethod(actions.create_mail_draft)
    fresh = staticmethod(actions.fresh_draft)
    check = staticmethod(actions.full_check)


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
        self.open_id = None
        self.walk = False
        self.scroll = 0
        self.note = ""
        self.talk_input = ""
        self.talk_scroll = 0
        self.transcript = []
        self.streaming = None  # the transcript entry Alfred's reply is being written into
        self.said = []  # what Alfred's hooks said during the running turn
        self.proposal = None
        self.proposals = []
        self.answered = []  # what became of each setup change, for the session
        self.toast = None  # (text, "ok" | "warn")
        self.confirm = None  # (question, label, action) waiting for y or n
        self.worker = None
        self.redrafting = None  # (item id, the draft text before) while the session redrafts
        self.exited = None  # why the session ended, once it has
        self.watching = conversation is not None
        self.witty_turn = 0
        self._count = None
        self.watch_rows = []
        self.reload()

    # What the views read.

    @property
    def watched_titles(self):
        return model.watched_titles(self.cfg)

    @property
    def lookup_titles(self):
        return model.lookup_titles(self.cfg)

    def clock(self) -> str:
        return self.now.astimezone().strftime("%H:%M")

    def count_line(self) -> str:
        return self.wording.count_line(len(self.rows), self.witty_turn)

    def open_row(self):
        return next((row for row in self.rows if row.id == self.open_id), None)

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
        self.scroll = min(self.scroll, canvas.scroll_limit)
        return canvas

    # The list.

    def reload(self) -> None:
        """Redraw from Alfred's list: the rows, numbered as `alfred list` numbers them."""
        doc = self.store.load_items()
        if merge.housekeeping(doc, now_utc()):
            self.store.update_items(lambda d: merge.housekeeping(d, now_utc()))
            doc = self.store.load_items()
        at = self.rows[self.cursor].id if self.rows and self.cursor < len(self.rows) else None
        self.rows = model.rows(doc, self.now)
        ids = [row.id for row in self.rows]
        self.cursor = ids.index(at) if at in ids else min(self.cursor, max(0, len(self.rows) - 1))
        if len(self.rows) != self._count:
            if self._count is not None and self.rows:
                self.witty_turn += 1  # a new count line each time the count changes, never in between
            self._count = len(self.rows)
        if self.open_id is not None and self.open_id not in ids:
            self.open_id = None
            if self.screen in ("item", "respond", "change"):
                self.screen = "list"
        self.watch_rows = model.watched(self.paths, self.cfg, self.now)
        self.report()

    def report(self) -> None:
        busy = self.activity() is not None
        self.reporter.report(herdr.state(len(self.rows), busy), herdr.label(len(self.rows)))

    def say(self, text, kind="ok") -> None:
        self.toast = (text, kind)

    # Keys. Each returns False to quit.

    def key(self, key) -> bool:
        if key == "resize":
            return True
        if self.confirm is not None:
            question, label, action = self.confirm
            if key in ("y", "n", "esc"):
                self.confirm = None
                if key == "y":
                    self.run(label, self.open_id, action)
            return True
        self.toast = None
        handler = {"list": self._list_key, "item": self._item_key, "respond": self._respond_key,
                   "change": self._change_key, "talk": self._talk_key}[self.screen]
        result = handler(key)
        self.report()
        return result is not False

    def _list_key(self, key):
        if key == "q":
            return False
        if key in ("up", "down") and self.rows:
            self.cursor = max(0, min(len(self.rows) - 1, self.cursor + (1 if key == "down" else -1)))
        elif key == "enter" and self.rows:
            self.walk = False
            self.open(self.rows[self.cursor].id)
        elif key == "space" and self.rows:
            self.walk = True
            self.open(self.rows[0].id)
        elif key == "t":
            self.open_talk()
        elif key == "c":
            self.start_check()
        return True

    def open(self, item_id, screen="item") -> None:
        self.open_id = item_id
        self.screen = screen
        self.scroll = 0
        self.cursor = next((i for i, row in enumerate(self.rows) if row.id == item_id), self.cursor)
        self.store.update_items(lambda doc: merge.mark_told(doc, item_id, iso(now_utc())))

    def back_to_list(self) -> None:
        self.screen = "list"
        self.walk = False
        self.open_id = None

    def _scroll(self, key) -> bool:
        step = {"up": -1, "down": 1, "pgup": -10, "pgdn": 10}.get(key)
        if step is None:
            return False
        self.scroll = max(0, self.scroll + step)
        return True

    def _item_key(self, key):
        row = self.open_row()
        if key == "esc" or row is None:
            self.back_to_list()
        elif self._scroll(key):
            pass
        elif key == "a":
            self.after(actions.acknowledge(self.store, row.item), row)
        elif key == "r":
            self.screen = "respond"
            self.scroll = 0
        elif key == "n":
            self.next_after(row)
        elif key == "o":
            if not self.effects.open(row.item.get("link", "")):
                self.say("This item has no link to open.", "warn")
        elif key == "t":
            self.open_talk()
        elif key == "q":
            return False
        return True

    def _respond_key(self, key):
        row = self.open_row()
        if key == "esc" or row is None:
            self.screen = "item" if row else "list"
            return True
        if self._scroll(key):
            return True
        choices = {option[0] for option in model.respond_options(row.item)}
        if key not in choices:
            return True
        if self.worker is not None and self.worker.item_id == row.id:
            self.say("Still working on this one: %s." % self.worker.label, "warn")
            return True
        if self.redrafting and self.redrafting[0] == row.id and key != "2":
            self.say("Alfred is still redrafting; the new text will show here first.", "warn")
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
        row = self.open_row()
        if key == "esc" or row is None:
            self.screen = "respond" if row else "list"
        elif key == "enter":
            self.change(row)
        elif key == "backspace":
            self.note = self.note[:-1]
        elif key == "clear":
            self.note = ""
        else:
            self.note = typed(self.note, key)
        return True

    def change(self, row) -> None:
        """Change the message: the session redrafts with the note, unless the draft is already in
        the mailbox or there is no session; then Alfred's own fresh-draft step does it."""
        note = " ".join(self.note.split())
        if not note:
            self.say("Say what should change, then press enter.", "warn")
            return
        draft = row.item.get("draft") or {}
        self.screen = "respond"
        if draft.get("gmail_draft_id") or not self.session_ready():
            item = copy.deepcopy(row.item)
            self.run("writing a fresh draft", row.id,
                     lambda cancel: self.effects.fresh(self.paths, self.cfg, item, note, cancel))
            return
        self.redrafting = (row.id, draft.get("text") or "")
        self.conversation.send("change", "Alfred app: change the draft for %s (%s): %s" % (
            row.id, row.item["key"], note))
        self.say("Alfred is redrafting with your note; the new text shows here before anything goes.")

    def next_after(self, row) -> None:
        """Skip ahead to the next item on the list, or back to the list after the last."""
        index = self.rows.index(row)
        if index + 1 < len(self.rows):
            self.open(self.rows[index + 1].id)
        else:
            self.back_to_list()

    # Talking.

    def open_talk(self) -> None:
        if self.screen != "talk":
            self.back_to = self.screen if self.screen != "change" else "respond"
        self.screen = "talk"
        self.talk_scroll = 0

    def _talk_key(self, key):
        if key == "esc":
            self.screen = self.back_to if (self.back_to == "list" or self.open_row()) else "list"
        elif self.proposal is not None:
            if key in ("y", "n"):
                self.decide(key == "y")
        elif key == "pgup":
            self.talk_scroll += 5
        elif key == "pgdn":
            self.talk_scroll = max(0, self.talk_scroll - 5)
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
        if not self.session_ready():
            self.say(self.session_note(), "warn")
            return
        self.talk_input = ""
        self.talk_scroll = 0
        self.add("you", text)
        self.conversation.send("person", text)

    def add(self, who, text) -> None:
        self.transcript.append((who, text))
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
            self.open_talk()

    # Background work: one action at a time.

    def run(self, label, item_id, action) -> None:
        if self.worker is not None:
            self.say("Wait a moment: %s." % self.worker.label, "warn")
            return
        self.worker = actions.Worker(label, item_id, action, self.events.put)
        self.worker.start()

    def start_check(self) -> None:
        if self.worker is not None:
            self.say("Wait a moment: %s." % self.worker.label, "warn")
            return
        self.say("Checking every watched source now.")
        self.run("checking now", None, lambda cancel: self.effects.check(self.paths, self.cfg, cancel))

    def after(self, done, row) -> None:
        """After an action on row's item: it left the list, or must be shown again, or stays."""
        position = self.rows.index(row) if row in self.rows else self.cursor
        self.reload()
        if done.changed and self.open_row() is not None:
            self.open(row.id, "respond")
            self.say(done.message, "warn")
            return
        self.say(done.message, "ok" if done.closed else "warn")
        if not done.closed:
            return
        if self.walk and self.rows:  # the next open item, or one skipped earlier, until none is left
            self.open(self.rows[position if position < len(self.rows) else 0].id)
            return
        self.back_to_list()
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
        if name == "text":
            if self.streaming is None:
                self.add("alfred", "")
                self.streaming = len(self.transcript) - 1
            who, text = self.transcript[self.streaming]
            self.transcript[self.streaming] = (who, (text + value[1]).lstrip("\n"))
        elif name == "said":
            self.said.append(value)
        elif name == "turn_end":
            self.turn_end(*value)
        elif name == "exited":
            self.exited = value or "it stopped"
            self.watching = False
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
            if done.offer is not None:
                self.confirm = done.offer
                self.say(done.message, "warn")
                return
            row = next((r for r in self.rows if r.id == worker.item_id), None)
            if row is None:
                self.reload()
                self.say(done.message, "ok" if worker.item_id is None or done.closed else "warn")
            else:
                self.after(done, row)

    def turn_end(self, kind, ok, text) -> None:
        if self.streaming is None and text:
            self.add("alfred", text)
        elif self.streaming is not None and not self.transcript[self.streaming][1] and text:
            self.transcript[self.streaming] = ("alfred", text)
        self.streaming = None
        said, self.said = self.said, []
        for line in said:
            self.add("note", line)
        self.reload()
        if not ok:
            self.say("Alfred could not finish that: %s" % (text or "the turn failed")[:200], "warn")
        elif kind == "change":
            self.redrafted(text)
        elif kind in ("start", "watcher") and self.screen != "talk":
            line = (text.strip().split("\n") or [""])[0] or (said[-1] if said else "")
            if line:
                self.say(line)
        if kind == "change":
            self.redrafting = None
        self.take_proposals()

    def redrafted(self, text) -> None:
        if not self.redrafting:
            return
        item_id, before = self.redrafting
        row = next((r for r in self.rows if r.id == item_id), None)
        if row is None:
            self.say("That item left the list while Alfred redrafted it.", "warn")
            return
        if ((row.item.get("draft") or {}).get("text") or "") == before:
            self.say("The draft did not change. %s" % (text.strip().split("\n") or [""])[0], "warn")
            return
        if self.screen in ("respond", "change", "item") and self.open_id == item_id:
            self.screen = "respond"
            self.scroll = 0
        self.say("Here is the new draft, sir. Nothing has gone anywhere.")

    def shutdown(self) -> None:
        """Stop what runs in the background; the caller closes the session and the watcher."""
        if self.worker is not None:
            self.worker.stop()
