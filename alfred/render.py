"""Text for the pane. Everything from a message is cleaned first (see alfred/text.py)."""

from __future__ import annotations

import textwrap
from datetime import datetime

from alfred import merge
from alfred.state import iso, parse_iso
from alfred.text import clean, clean_block

SOURCE_LABEL = {"slack": "Slack", "gmail": "Gmail"}


def age(stamp, now) -> str:
    moment = parse_iso(stamp)
    if moment is None:
        return ""
    minutes = max(0, int((now - moment).total_seconds() // 60))
    if minutes < 60:
        return "%dm" % minutes
    if minutes < 48 * 60:
        return "%dh" % (minutes // 60)
    return "%dd" % (minutes // (24 * 60))


def note(item) -> str:
    draft = item.get("draft") or {}
    if merge.maybe_sent(item):
        return "may have been sent"
    if item.get("status") == "awaiting_choice":
        return "needs your choice"
    if item.get("status") == "waiting_on_you":
        return "you're sending it"
    if draft.get("needs_input"):
        return "draft needs input"
    if draft.get("to") == "gmail" and draft.get("gmail_draft_id"):
        return "draft out of date" if draft.get("outdated") else "draft in Gmail"
    if draft.get("text"):
        return "draft ready"
    return ""


def local_hhmm(stamp) -> str:
    moment = parse_iso(stamp)
    return moment.astimezone().strftime("%H:%M") if moment else "--:--"


def header(doc, status, next_check, checking, now=None) -> str:
    now_iso = iso(now) if now is not None else None
    count = len(merge.visible(doc, now_iso=now_iso))
    snoozed = len(merge.snoozed_items(doc, now_iso))
    parts = ["Alfred", "%d %s you%s" % (count, "needs" if count == 1 else "need",
                                         " (%d snoozed)" % snoozed if snoozed else "")]
    last = status.get("last_result") or {}
    if checking:
        parts.append("checking since %s" % checking)
    elif last:
        state = "ok" if last.get("ok") else "failed"
        parts.append("last check %s %s" % (local_hhmm(last.get("at")), state))
    if next_check is not None:
        same_day = next_check.date() == datetime.now().date()
        parts.append("next %s" % next_check.strftime("%H:%M" if same_day else "%a %H:%M"))
    return "  |  ".join(parts)


NOTE_WIDTH = 18  # the longest note


def _middle(title, where, waited, room) -> str:
    """Title first: shorten the place, then drop it, before cutting the title."""
    for detail in (", ".join(p for p in (where, waited) if p),
                   ", ".join(p for p in (clean(where, 16), waited) if p),
                   waited):
        text = "%s (%s)" % (title, detail) if detail else title
        if len(text) <= room:
            return text
    suffix = " (%s)" % waited if waited else ""
    return clean(title, max(8, room - len(suffix))) + suffix


def row(item, now, width) -> str:
    label = SOURCE_LABEL.get(item.get("source"), clean(item.get("source"), 6))
    waited = age(item.get("asked_at") or item.get("first_seen_at"), now)
    if merge.reminded(item):
        waited = ", ".join(p for p in (waited, "reminded %dx" % merge.reminded(item)) if p)
    left = "%-5s %-4s %-6s %-7s " % (item.get("urgency", ""), item["id"], label, item.get("kind", ""))
    room = max(20, width - len(left) - NOTE_WIDTH - 2)
    middle = _middle(clean(item.get("title")), clean(item.get("where"), 30), waited, room)
    line = ("%s%-*s  %s" % (left, room, middle[:room], note(item))).rstrip()
    indent = " " * len(left)
    return "\n".join([line] + [indent + part for part in
                                textwrap.wrap(clean(mail_draft(item)), max(20, width - len(left)))])


def mail_draft(item) -> str:
    """Where a mail draft in the mailbox goes, and whether newer mail came after it."""
    draft = item.get("draft") or {}
    if draft.get("to") != "gmail" or not draft.get("gmail_draft_id"):
        return ""
    recipients = ", ".join(draft.get("recipients") or []) or "no recipients"
    return "Gmail draft to %s%s" % (recipients, ", written before the latest mail"
                                     if draft.get("outdated") else "")


KEYS = "r:review o:open d:done x:dismiss z:snooze f:redraft c:check p:prefs q:quit"


def render_list(doc, status, now, width=100, next_check=None, checking=None, message="") -> str:
    lines = [header(doc, status, next_check, checking, now), ""]
    items = merge.visible(doc, now_iso=iso(now))
    if not items:
        lines.append("Nothing needs you right now.")
    for item in items:
        lines.append(row(item, now, width))
    error = status.get("last_error")
    if error and not (status.get("last_result") or {}).get("ok", True):
        lines += ["", "Last check failed: %s" % clean(error, width - 20)]
    if message:
        lines += [""] + textwrap.wrap(clean(message), width)
    lines += ["", KEYS]
    return "\n".join(lines)


def destination(item) -> str:
    draft = item.get("draft") or {}
    refs = item.get("refs") or {}
    if draft.get("to") == "slack":
        channel = clean(refs.get("channel_id"), 40)
        if not channel:
            return "for Slack, with no conversation to reply in"
        if refs.get("thread_ts"):
            return "replying in %s, thread %s" % (channel, clean(refs["thread_ts"], 40))
        return "replying in %s, not in a thread" % channel
    if draft.get("to") == "gmail":
        return "saved in Gmail" if draft.get("gmail_draft_id") else "for Gmail"
    return "not sent anywhere"


def render_detail(item, width=100) -> str:
    draft = item.get("draft") or {}
    label = SOURCE_LABEL.get(item.get("source"), clean(item.get("source")))
    lines = [
        "%s  %s  %s" % (item["id"], label, clean(item.get("title"), width - 20)),
        "From:  %s" % clean(item.get("from"), width - 7),
        "Where: %s" % clean(item.get("where"), width - 7),
        "Why:   %s" % clean(item.get("why"), width - 7),
        "",
    ]
    excerpt = clean(item.get("excerpt"))
    if excerpt:
        lines += textwrap.wrap('"%s"' % excerpt, width) + [""]
    if merge.maybe_sent(item):
        lines += ["This reply may have been sent, check first.", ""]
    if draft.get("text"):
        lines.append("Draft, %s%s:" % (destination(item),
                                       ", needs your input" if draft.get("needs_input") else ""))
        for paragraph in clean_block(draft["text"]).splitlines() or [""]:
            lines += ["  " + line for line in (textwrap.wrap(paragraph, width - 2) or [""])]
    else:
        lines.append("No draft.")
    return "\n".join(lines)


def render_dry_run(items, closes, width=100) -> str:
    if not items and not closes:
        return "Nothing would be added or closed."
    lines = []
    for item in items:
        label = SOURCE_LABEL.get(item.get("source"), clean(item.get("source")))
        lines.append("would add  %-6s %-7s %-5s %s" % (label, item.get("kind"), item.get("urgency"),
                                                     clean(item.get("title"), width - 32)))
        draft = item.get("draft") or {}
        if draft.get("text"):
            lines.append("           draft: %s" % clean(draft["text"], width - 18))
    for closing in closes:
        lines.append("would close %s (%s)" % (clean(closing.get("key"), 60), closing.get("reason")))
    return "\n".join(lines)
