"""When checks are due. Works in local wall-clock time, so after the laptop sleeps through one or
more scheduled times, exactly one catch-up check is due, not one per missed time."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from alfred.state import parse_iso

RETRY_MINUTES = 15


def to_local_naive(moment) -> datetime:
    """A UTC-aware datetime as naive local time (schedule times are local)."""
    return moment.astimezone().replace(tzinfo=None)


def slots_on(day, times):
    return [datetime(day.year, day.month, day.day, hour, minute) for hour, minute in times]


def latest_slot(now_local, times, days):
    """The most recent scheduled time at or before now, looking back up to 8 days."""
    for back in range(0, 9):
        day = (now_local - timedelta(days=back)).date()
        if day.weekday() not in days:
            continue
        candidates = [slot for slot in slots_on(day, times) if slot <= now_local]
        if candidates:
            return max(candidates)
    return None


def next_slot(now_local, times, days):
    for ahead in range(0, 9):
        day = (now_local + timedelta(days=ahead)).date()
        if day.weekday() not in days:
            continue
        candidates = [slot for slot in slots_on(day, times) if slot > now_local]
        if candidates:
            return min(candidates)
    return None


def is_due(now_local, status, times, days):
    """Return (due, reason). status holds last_attempt_at, last_success_at, retry_at (UTC ISO)."""
    last_attempt = parse_iso(status.get("last_attempt_at"))
    if last_attempt is None and not status.get("last_success_at"):
        return True, "first check"
    retry_at = parse_iso(status.get("retry_at"))
    if retry_at is not None and to_local_naive(retry_at) <= now_local:
        return True, "retry after a failed check"
    slot = latest_slot(now_local, times, days)
    if slot is not None and (last_attempt is None or slot > to_local_naive(last_attempt)):
        return True, "scheduled"
    return False, ""


def retry_time(now_utc):
    return (now_utc + timedelta(minutes=RETRY_MINUTES)).astimezone(timezone.utc)
