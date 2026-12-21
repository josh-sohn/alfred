"""The list as text, for `alfred list` and `alfred check --dry-run`. Everything from a message is
cleaned first (see alfred/text.py)."""

from __future__ import annotations

import textwrap

from alfred import merge, sources
from alfred.state import parse_iso
from alfred.text import clean


def source_label(name) -> str:
    """A source's short name, as its source.json titles it."""
    return clean(sources.title(name) or "other", 12)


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
    if (item.get("research") or {}).get("warnings"):
        return "check the draft"
    if item.get("status") == "awaiting_choice":
        return "needs your choice"
    if item.get("status") == "waiting_on_you":
        return "you're sending it"
    if draft.get("needs_input"):
        return "draft needs input"
    if draft.get("outdated"):
        return "draft out of date"
    if merge.in_mailbox(draft) and draft.get("gmail_draft_id"):
        return "draft in %s" % source_label(draft["to"])
    if draft.get("text"):
        return "draft ready"
    return ""


def local_hhmm(stamp) -> str:
    moment = parse_iso(stamp)
    return moment.astimezone().strftime("%H:%M") if moment else "--:--"


def header(doc, status) -> str:
    count = len(merge.checklist(doc))
    parts = ["Alfred", "%d %s you" % (count, "needs" if count == 1 else "need")]
    last = status.get("last_result") or {}
    if last:
        state = "ok" if last.get("ok") else "failed"
        parts.append("last check %s %s" % (local_hhmm(last.get("at")), state))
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


def row(item, now, width, number) -> str:
    label = source_label(item.get("source"))
    waited = age(item.get("asked_at") or item.get("first_seen_at"), now)
    if merge.reminded(item):
        waited = ", ".join(p for p in (waited, "reminded %dx" % merge.reminded(item)) if p)
    left = "%2d) %-5s %-4s %-6s %-7s " % (number, item.get("urgency", ""), item["id"], label,
                                          item.get("kind", ""))
    room = max(20, width - len(left) - NOTE_WIDTH - 2)
    middle = _middle(clean(item.get("title")), clean(item.get("where"), 30), waited, room)
    line = ("%s%-*s  %s" % (left, room, middle[:room], note(item))).rstrip()
    indent = " " * len(left)
    room = max(20, width - len(left))
    found = [indent + piece for part in research_lines(item)  # wrapped, a link kept whole
             for piece in textwrap.wrap(clean(part), room, subsequent_indent="  ",
                                        break_long_words=False, break_on_hyphens=False)]
    return "\n".join([line] + [indent + part for part in textwrap.wrap(clean(mail_draft(item)), room)]
                     + found)


def research_lines(item) -> list:
    """What research found for the item, for the person to check before sending: the brief, each
    fact with the link it came from, and any warning about the draft. One line each, uncut."""
    research = item.get("research") or {}
    lines = ["Brief: %s" % research["brief"]] if research.get("brief") else []
    for fact in research.get("facts") or []:
        lines.append("- %s%s%s" % (fact.get("text"), " (internal)" if fact.get("internal") else "",
                                   " %s" % fact["link"] if fact.get("link") else ""))
    lines += ["Check: %s" % warning for warning in research.get("warnings") or []]
    return lines


def mail_draft(item) -> str:
    """Where a mail draft in the mailbox goes, and whether newer mail came after it."""
    draft = item.get("draft") or {}
    if not merge.in_mailbox(draft) or not draft.get("gmail_draft_id"):
        return ""
    recipients = ", ".join(draft.get("recipients") or []) or "no recipients"
    return "%s draft to %s%s" % (source_label(draft["to"]), recipients, ", written before the latest mail"
                                     if draft.get("outdated") else "")


def render_list(doc, status, now, width=100) -> str:
    lines = [header(doc, status), ""]
    items = merge.checklist(doc)
    if not items:
        lines.append("Nothing needs you right now.")
    for number, item in enumerate(items, 1):
        lines.append(row(item, now, width, number))
    error = status.get("last_error")
    if error and not (status.get("last_result") or {}).get("ok", True):
        lines += ["", "Last check failed: %s" % clean(error, width - 20)]
    return "\n".join(lines)


def render_dry_run(items, closes, width=100) -> str:
    if not items and not closes:
        return "Nothing would be added or closed."
    lines = []
    for item in items:
        label = source_label(item.get("source"))
        lines.append("would add  %-6s %-7s %-5s %s" % (label, item.get("kind"), item.get("urgency"),
                                                     clean(item.get("title"), width - 32)))
        draft = item.get("draft") or {}
        if draft.get("text"):
            lines.append("           draft: %s" % clean(draft["text"], width - 18))
    for closing in closes:
        lines.append("would close %s (%s)" % (clean(closing.get("key"), 60), closing.get("reason")))
    return "\n".join(lines)
