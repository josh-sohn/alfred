"""`alfred review`: walk the Slack replies waiting for the person's choice, one at a time."""

from __future__ import annotations

from alfred import desktop, merge
from alfred.render import render_detail
from alfred.state import Store, iso, now_utc

PROMPT = "[m] I'll send it myself   [e] edit   [x] dismiss   [n] later   [q] stop"
CHOICES = "mexnq"


class Actions:
    """The side effects review needs, replaceable in tests."""

    copy = staticmethod(desktop.copy_to_clipboard)
    open = staticmethod(desktop.open_link)
    edit = staticmethod(desktop.edit_text)


def pending(doc):
    return [item for item in merge.visible(doc) if item.get("status") == "awaiting_choice"]


def send_myself(store, item, actions) -> str:
    text = (item.get("draft") or {}).get("text", "")
    copied = actions.copy(text)
    opened = actions.open(item.get("link", ""))
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "waiting_on_you", iso(now_utc())))
    store.event("manual", item=item["id"], source=item.get("source"))
    parts = ["Copied the draft." if copied else "Could not copy; the draft is shown above.",
             "Opened the conversation." if opened else "Open it from the link with `alfred open %s`." % item["id"]]
    return " ".join(parts) + " Alfred closes the item once your reply shows up."


def edit_draft(paths, store, item, actions) -> None:
    draft = item.get("draft") or {}
    before = draft.get("text", "")
    after = actions.edit(before, paths.state_dir)
    if after.strip() and after != before:
        def change(doc):
            target = merge.find(doc, item["id"])
            target["draft"]["text"] = after
            target["draft"]["edited"] = True
            target["user_changed_at"] = iso(now_utc())
        store.update_items(change)


def dismiss(paths, store, item, term) -> str:
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "dismissed", iso(now_utc())))
    store.event("dismissed", item=item["id"], source=item.get("source"))
    return "Dismissed."


def run_review(paths, cfg, term, actions=Actions) -> int:
    store = Store(paths)
    queue = [item["id"] for item in pending(store.load_items())]
    if not queue:
        term.say("No Slack replies are waiting for your choice.")
        return 0
    handled = 0
    for item_id in queue:
        while True:
            item = merge.find(store.load_items(), item_id)
            if item is None or item.get("status") != "awaiting_choice":
                break
            term.say("\n" + render_detail(item, term.width() - 2) + "\n")
            key = term.choose(PROMPT, CHOICES)
            if key == "q":
                return handled
            if key == "n":
                break
            if key == "e":
                with term.lines():
                    edit_draft(paths, store, item, actions)
                continue
            if key == "m":
                term.say(send_myself(store, item, actions))
            elif key == "x":
                term.say(dismiss(paths, store, item, term))
            handled += 1
            break
    return handled
