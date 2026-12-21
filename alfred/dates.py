"""Dates of importance to the person, for the calendar: a meeting they are invited to or that is
being scheduled with them, a deadline asked of them, or a due date on a work item assigned to
them.

A check returns them as it reads (`dates` and `dates_gone` in alfred.result.v1). Alfred keeps
them beside the items, in items.json, one per key: a later check that returns the same key
updates that date rather than adding it again, and one that names it gone removes it. A date
drops off by itself once it has passed. Each date's `at` is a day (YYYY-MM-DD, in the person's
local time) when only the day is known, else a time as ISO 8601 UTC.
"""

from __future__ import annotations

import re
from datetime import date

from alfred.state import iso, parse_iso, parse_moment
from alfred.text import trim

DAY = re.compile(r"^\d{4}-\d{2}-\d{2}$")
LIMITS = {"key": 300, "source": 60, "title": 160, "from": 120, "link": 1000, "item": 300}


def clean(raw):
    """A date as a check returned it, trimmed, with its `at` as Alfred stores it; None when `at`
    is neither a day nor a time."""
    at = stored_at(raw.get("at"))
    if not at:
        return None
    out = {key: trim(raw.get(key), limit) for key, limit in LIMITS.items()}
    out["at"] = at
    return out


def stored_at(text) -> str:
    """A day as YYYY-MM-DD, or a time as ISO 8601 UTC; empty when it is neither."""
    text = str(text or "").strip()
    if DAY.match(text):
        try:
            return date.fromisoformat(text).isoformat()
        except ValueError:
            return ""
    moment = parse_moment(text)
    return iso(moment) if moment else ""


def local_when(entry):
    """(the day, the time or None when only the day is known), in the person's local time."""
    at = entry.get("at") or ""
    if DAY.match(at):
        return date.fromisoformat(at), None
    moment = parse_iso(at).astimezone()
    return moment.date(), moment


def passed(entry, now) -> bool:
    """Has the date passed: its time, or, for a day alone, the whole day? One Alfred cannot read,
    as from a hand-edited items.json, counts as passed."""
    if stored_at(entry.get("at")) != entry.get("at"):
        return True
    day, moment = local_when(entry)
    return moment < now if moment else day < now.astimezone().date()


def apply(doc, result) -> None:
    """Apply a result's dates to the stored ones: each key once, the newest word on it winning,
    and those named gone removed."""
    stored = {entry["key"]: entry for entry in doc.get("dates", [])}
    for raw in result.get("dates") or []:
        entry = clean(raw)
        if entry is not None:
            stored[entry["key"]] = entry
    for gone in result.get("dates_gone") or []:
        stored.pop(gone.get("key"), None)
    doc["dates"] = list(stored.values())


def drop_passed(doc, now) -> bool:
    """Drop the dates that have passed. True if any went."""
    kept = [entry for entry in doc.get("dates", []) if not passed(entry, now)]
    changed = len(kept) != len(doc.get("dates", []))
    doc["dates"] = kept
    return changed


def upcoming(doc, now) -> list:
    """The dates from now on, soonest first; on one day, those with no time before the rest."""
    def order(entry):
        day, moment = local_when(entry)
        return day, moment is not None, moment.time() if moment else None, entry.get("title") or ""
    return sorted((entry for entry in doc.get("dates", []) if not passed(entry, now)), key=order)
