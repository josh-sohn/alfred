"""`alfred review`: walk the Slack replies waiting for the person's choice, one at a time.

`s` is the person's yes for that one message: the exact text and where it goes are on screen
right above the prompt. There is no way to send several at once.
"""

from __future__ import annotations

from alfred import desktop, merge
from alfred.render import render_detail
from alfred.send import send_item
from alfred.state import Store, iso, now_utc
from alfred.text import draft_text, has_open_question

PROMPT = "[s] send it for me  [m] I'll send it  [e] edit  [x] dismiss  [n] later  [q] stop"
CHOICES = "smexnq"


class Actions:
    """The side effects review needs, replaceable in tests."""

    copy = staticmethod(desktop.copy_to_clipboard)
    open = staticmethod(desktop.open_link)
    edit = staticmethod(desktop.edit_text)
    send = staticmethod(send_item)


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
    before = (item.get("draft") or {}).get("text", "")
    after = draft_text(actions.edit(before, paths.state_dir))
    if after and after != before:
        def change(doc):
            target = merge.find(doc, item["id"])
            target["draft"]["text"] = after
            target["draft"]["edited"] = True
            target["draft"]["needs_input"] = has_open_question(after)
            target["user_changed_at"] = iso(now_utc())
        store.update_items(change)


def dismiss(store, item) -> str:
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "dismissed", iso(now_utc())))
    store.event("dismissed", item=item["id"], source=item.get("source"))
    return "Dismissed."


def send_for_me(paths, cfg, item, term, actions):
    """Send the item as shown. Returns the result; its outcome is "changed" if the draft moved on."""
    term.say("Sending...")
    result = actions.send(paths, cfg, item)
    term.say(result.message + ("  %s" % result.permalink if result.permalink else ""))
    return result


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
            store.update_items(lambda doc: merge.mark_told(doc, item_id, iso(now_utc())))
            key = term.choose(PROMPT, CHOICES)
            if key == "q":
                return handled
            if key == "n":
                break
            if key == "e":
                with term.lines():
                    edit_draft(paths, store, item, actions)
                continue
            if key == "s":
                if send_for_me(paths, cfg, item, term, actions).outcome == "changed":
                    continue
            elif key == "m":
                term.say(send_myself(store, item, actions))
            elif key == "x":
                term.say(dismiss(store, item))
            handled += 1
            break
    if handled:
        term.say("\nThat was the last one. Press any key to go back.")
        term.read_key(None)
    return handled
