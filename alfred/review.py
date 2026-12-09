"""`alfred review`: walk the Slack replies waiting for the person's choice, one at a time.

`s` is the person's yes for that one message: the exact text and where it goes are on screen
right above the prompt. There is no way to send several at once.
"""

from __future__ import annotations

from datetime import date

from alfred import desktop, merge
from alfred.render import clean, render_detail
from alfred.send import has_open_question, send_item
from alfred.state import Store, append_jsonl, iso, now_utc

PROMPT = "[s] send it for me  [m] I'll send it  [e] edit  [x] dismiss  [n] later  [q] stop"
CHOICES = "smexnq"
VOICE_KEEP = 20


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


def remember_edit(paths, item, before, after) -> None:
    """Keep the person's last few edits; checks show them to the drafter as examples."""
    entries = []
    if paths.voice_file.exists():
        entries = [line for line in paths.voice_file.read_text(encoding="utf-8").splitlines() if line]
    paths.voice_file.write_text("\n".join(entries[-(VOICE_KEEP - 1):]) + ("\n" if entries else ""),
                                encoding="utf-8")
    paths.voice_file.chmod(0o600)
    append_jsonl(paths.voice_file, {"at": iso(now_utc()), "source": item.get("source"),
                                    "kind": item.get("kind"), "before": before, "after": after})


def edit_draft(paths, store, item, actions) -> None:
    draft = item.get("draft") or {}
    before = draft.get("text", "")
    after = actions.edit(before, paths.state_dir)
    if after.strip() and after != before:
        def change(doc):
            target = merge.find(doc, item["id"])
            target["draft"]["text"] = after
            target["draft"]["edited"] = True
            target["draft"]["needs_input"] = has_open_question(after)
            target["user_changed_at"] = iso(now_utc())
        store.update_items(change)
        remember_edit(paths, item, before, after)


def learn(paths, item, reason) -> None:
    """Add the person's reason for a dismissal under "Learned" in their preferences."""
    reason = clean(reason, 200)
    if not reason or not paths.preferences_file.exists():
        return
    text = paths.preferences_file.read_text(encoding="utf-8")
    if "\n## Learned" not in "\n" + text:
        text = text.rstrip("\n") + "\n\n## Learned\n"
    line = "- %s (from a dismissed %s item, %s)\n" % (reason, item.get("source", ""), date.today().isoformat())
    paths.preferences_file.write_text(text.rstrip("\n") + "\n" + line, encoding="utf-8")


def dismiss(paths, store, item, term) -> str:
    reason = term.ask("Why does this not need you? Alfred adds it to your preferences (Enter to skip): ")
    store.update_items(lambda doc: merge.set_status(doc, item["id"], "dismissed", iso(now_utc())))
    store.event("dismissed", item=item["id"], source=item.get("source"), learned=bool(reason))
    learn(paths, item, reason)
    return "Dismissed." + (" Noted in your preferences." if reason else "")


def send_for_me(paths, cfg, item, term, actions) -> str:
    term.say("Sending...")
    result = actions.send(paths, cfg, item["id"])
    return result.message + ("  %s" % result.permalink if result.permalink else "")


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
            if key == "s":
                term.say(send_for_me(paths, cfg, item, term, actions))
            elif key == "m":
                term.say(send_myself(store, item, actions))
            elif key == "x":
                term.say(dismiss(paths, store, item, term))
            handled += 1
            break
    if handled:
        term.say("\nThat was the last one. Press any key to go back.")
        term.read_key(None)
    return handled

