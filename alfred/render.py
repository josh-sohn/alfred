"""Text for the pane. Everything from a message is cleaned first: text written by other people
must not be able to move the cursor, change colours or retitle the terminal."""

from __future__ import annotations

import textwrap
import unicodedata
from datetime import datetime

from alfred import merge
from alfred.state import parse_iso

SOURCE_LABEL = {"slack": "Slack", "gmail": "Gmail"}


def clean(text, limit=None) -> str:
    text = "" if text is None else str(text)
    out = []
    for char in text:
        if char in "\n\r\t":
            out.append(" ")
        elif unicodedata.category(char) in ("Cc", "Cf", "Co", "Cs"):
            continue
        else:
            out.append(char)
    text = " ".join("".join(out).split())
    if limit is not None and len(text) > limit:
        text = text[: max(0, limit - 3)] + "..."
    return text


def clean_block(text) -> str:
    """Like clean, but keeps line breaks (for showing a draft)."""
    lines = [clean(line) for line in ("" if text is None else str(text)).splitlines()]
    return "\n".join(lines)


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
    if item.get("status") == "awaiting_choice":
        return "needs your choice"
    if item.get("status") == "waiting_on_you":
        return "you're sending it"
    if draft.get("needs_input"):
        return "draft needs input"
    if draft.get("to") == "gmail" and draft.get("gmail_draft_id"):
        return "draft in Gmail"
    if draft.get("text"):
        return "draft ready"
    return ""


def local_hhmm(stamp) -> str:
    moment = parse_iso(stamp)
    return moment.astimezone().strftime("%H:%M") if moment else "--:--"


def header(doc, status, next_check, checking) -> str:
    count = len(merge.visible(doc))
    parts = ["Alfred", "%d %s you" % (count, "needs" if count == 1 else "need")]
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


NOTE_WIDTH = 17  # the longest note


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
    left = "%-5s %-4s %-6s %-7s " % (item.get("urgency", ""), item["id"], label, item.get("kind", ""))
    room = max(20, width - len(left) - NOTE_WIDTH - 2)
    middle = _middle(clean(item.get("title")), clean(item.get("where"), 30), waited, room)
    return ("%s%-*s  %s" % (left, room, middle[:room], note(item))).rstrip()


KEYS = "r review  o open  d done  x dismiss  z snooze  c check now  p prefs  q quit"


def render_list(doc, status, now, width=100, next_check=None, checking=None, message="") -> str:
    lines = [header(doc, status, next_check, checking), ""]
    items = merge.visible(doc)
    if not items:
        lines.append("Nothing needs you right now.")
    for item in items:
        lines.append(row(item, now, width))
    error = status.get("last_error")
    if error and not (status.get("last_result") or {}).get("ok", True):
        lines += ["", "Last check failed: %s" % clean(error, width - 20)]
    if message:
        lines += ["", clean(message, width)]
    lines += ["", KEYS]
    return "\n".join(lines)


def destination(item) -> str:
    draft = item.get("draft") or {}
    refs = item.get("refs") or {}
    if draft.get("to") == "slack":
        return "replying in the thread" if refs.get("thread_ts") else "replying in the conversation"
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
