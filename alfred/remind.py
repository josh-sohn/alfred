"""Reminders: what Alfred remembers asking the person, and when to remind them again.

Reminders happen only at a check, never between checks, and only for items whose source that
check read without trouble, so a reminder never says "no reply yet" about something it could not
look at. Each item is reminded at most once per check. The next reminder counts from the last
time the person was told about the item, so after a long break an item is reminded once, at its
current step, never once per missed step.
"""

from __future__ import annotations

import re
from datetime import timedelta

from alfred import merge
from alfred.state import iso, parse_iso

DAY_NAMES = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
UNTIL_HELP = "2h, 30m, 16:00, tomorrow or a weekday such as fri"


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
    """When the item is next due a reminder: their own remind-me-later time if they set one,
    otherwise one gap after the wait began or they were last told, whichever is later."""
    if asked.get("remind_at"):
        return parse_iso(asked["remind_at"])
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
                     last_told_at=now_iso, remind_at=None)
        reminded.append(item)
    return reminded


def parse_until(text, now_local):
    """A remind-me-later time, as naive local time: 2h, 30m, 3d, 16:00 (the next one), tomorrow
    or a weekday (the start of that day). Raises ValueError for anything else."""
    text = (text or "").strip().lower()
    match = re.fullmatch(r"(\d{1,3})\s*([mhd])", text)
    if match:
        unit = {"m": "minutes", "h": "hours", "d": "days"}[match.group(2)]
        return now_local + timedelta(**{unit: int(match.group(1))})
    match = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if match and int(match.group(1)) < 24 and int(match.group(2)) < 60:
        at = now_local.replace(hour=int(match.group(1)), minute=int(match.group(2)), second=0,
                               microsecond=0)
        return at if at > now_local else at + timedelta(days=1)
    midnight = now_local.replace(hour=0, minute=0, second=0, microsecond=0)
    if text == "tomorrow":
        return midnight + timedelta(days=1)
    for number, name in enumerate(DAY_NAMES):
        if text in (name, name[:3]):
            return midnight + timedelta(days=(number - now_local.weekday() - 1) % 7 + 1)
    raise ValueError("cannot read %r as a time; use %s" % (text, UNTIL_HELP))


def waiting(doc, now):
    """How many items need the person now, and when the longest-waiting one was first shown."""
    items = merge.visible(doc, now_iso=iso(now))
    shown = [(item.get("asked") or {}).get("first_shown_at") or item.get("first_seen_at") or ""
             for item in items]
    return len(items), min([stamp for stamp in shown if stamp] or [None])
