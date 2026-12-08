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


DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]


def parse_snooze(text, now_local, times):
    """'2h', '30m', '16:00', 'tomorrow' or a weekday name -> naive local datetime.
    A day without a time means the first scheduled check time that day."""
    text = (text or "tomorrow").strip().lower()
    first = min(times) if times else (8, 30)
    if text[-1:] in ("m", "h") and text[:-1].isdigit():
        amount = int(text[:-1])
        return now_local + (timedelta(hours=amount) if text.endswith("h") else timedelta(minutes=amount))
    if ":" in text:
        hour, minute = (int(part) for part in text.split(":", 1))
        moment = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        return moment if moment > now_local else moment + timedelta(days=1)
    if text == "tomorrow":
        day = now_local + timedelta(days=1)
    elif text[:3] in DAYS:
        ahead = (DAYS.index(text[:3]) - now_local.weekday()) % 7 or 7
        day = now_local + timedelta(days=ahead)
    else:
        raise ValueError("say when: 2h, 30m, 16:00, tomorrow or a weekday")
    return day.replace(hour=first[0], minute=first[1], second=0, microsecond=0)


def local_naive_to_utc(moment):
    return moment.astimezone().astimezone(timezone.utc)
