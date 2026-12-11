"""Reminders: what Alfred remembers asking the person, and when to remind them again.

Reminders happen only when Alfred reads the sources (a check, or a session turn), never in
between, and only for items whose source that read covered without trouble, so a reminder never
says "no reply yet" about something it could not look at. Each item is reminded at most once per
read. The next reminder counts from the last time the person was told about the item, so after a
long break an item is reminded once, at its current step, never once per missed step.
"""

from __future__ import annotations

from datetime import timedelta

from alfred import merge
from alfred.state import iso, parse_iso


def gap(asked, cfg) -> timedelta:
    """How long after the person was last told about an item the next reminder comes."""
    step = int(asked.get("step") or 0)
    if asked.get("waiting_on") == "your_reply":
        if step == 0:
            return timedelta(hours=cfg.remind_own_reply_hours)
        step -= 1
    days = cfg.remind_after_days
    return timedelta(days=days[min(step, len(days) - 1)])


def due_at(asked, cfg):
    """When the item is next due a reminder: one gap after the wait began or they were last
    told, whichever is later."""
    stamps = [parse_iso(asked.get(key)) for key in ("waiting_since", "last_told_at")]
    stamps = [stamp for stamp in stamps if stamp is not None]
    return max(stamps) + gap(asked, cfg) if stamps else None


def remind(doc, now, cfg, sources_ok) -> list:
    """Mark and return the items due a reminder at this check."""
    now_iso = iso(now)
    reminded = []
    for item in doc.get("items", []):
        asked = merge.track(item, now_iso)
        if not asked.get("waiting_on") or item.get("source") not in sources_ok:
            continue
        when = due_at(asked, cfg)
        if when is None or when > now:
            continue
        asked.update(step=int(asked.get("step") or 0) + 1, nudges=merge.reminded(item) + 1,
                     last_told_at=now_iso)
        reminded.append(item)
    return reminded


def waiting(doc):
    """How many items need the person now, and when the longest-waiting one was first shown."""
    items = merge.checklist(doc)
    shown = [(item.get("asked") or {}).get("first_shown_at") or item.get("first_seen_at") or ""
             for item in items]
    return len(items), min([stamp for stamp in shown if stamp] or [None])
