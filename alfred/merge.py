"""Apply a check's result to the list, and the person's own actions.

The person's actions win: anything they did after a check started is not undone by that check.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from alfred.state import iso, parse_iso
from alfred.text import draft_text, has_open_question

OPEN = ("open", "awaiting_choice", "waiting_on_you")
CLOSED = ("done", "dismissed", "answered", "sent", "stale")
NEW_ROUND = ("answered", "done", "sent")
URGENCY_ORDER = {"now": 0, "today": 1, "later": 2}
KEEP_CLOSED_DAYS = 14
STALE_AFTER_DAYS = 14
ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
LIMITS = {"key": 300, "title": 200, "why": 240, "from": 120, "where": 160, "excerpt": 400,
          "link": 1000, "asked_at": 40, "last_activity": 120}
DRAFT_LIMIT = 6000
COPIED = ("kind", "urgency", "title", "why", "from", "where", "excerpt", "link", "asked_at",
          "last_activity")


class Summary:
    def __init__(self):
        self.new = []
        self.updated = []
        self.reopened = []
        self.closed = []


def _trim(value, limit):
    value = "" if value is None else str(value)
    return value if len(value) <= limit else value[: limit - 3] + "..."


def clean_upsert(up) -> dict:
    out = {key: _trim(up.get(key), limit) for key, limit in LIMITS.items()}
    out["source"] = str(up.get("source", ""))
    out["kind"] = up.get("kind")
    out["urgency"] = up.get("urgency")
    out["refs"] = {str(k): _trim(v, 200) for k, v in (up.get("refs") or {}).items()
                   if isinstance(v, (str, int, float))}
    draft = up.get("draft") or {}
    text = draft_text(_trim(draft.get("text"), DRAFT_LIMIT))
    if text:
        out["draft"] = {
            "text": text,
            "to": draft.get("to", "none"),
            "based_on": _trim(draft.get("based_on"), 120),
            "needs_input": has_open_question(text),
            "gmail_draft_id": _trim(draft.get("gmail_draft_id"), 200),
            "recipients": [_trim(r, 200) for r in draft.get("recipients") or []][:50],
            "url": _trim(draft.get("url"), 1000),
            "edited": False,
        }
    else:
        out["draft"] = None
    return out


def new_id(key, taken) -> str:
    digest = hashlib.sha1(key.encode("utf-8")).digest()
    chars = "".join(ID_ALPHABET[b % len(ID_ALPHABET)] for b in digest)
    for length in range(3, len(chars) + 1):
        candidate = chars[:length]
        if candidate not in taken:
            return candidate
    raise ValueError("cannot make a unique id")


def open_status(item) -> str:
    draft = item.get("draft") or {}
    if draft.get("to") == "slack" and draft.get("text"):
        return "awaiting_choice"
    return "open"


def _after(stamp, moment_iso) -> bool:
    return bool(stamp) and stamp > moment_iso


def apply_result(doc, result, started_iso, now_iso) -> Summary:
    summary = Summary()
    items = doc.setdefault("items", [])
    by_key = {item["key"]: item for item in items}
    taken = {item["id"] for item in items}

    for raw in result.get("upsert", []):
        up = clean_upsert(raw)
        existing = by_key.get(up["key"])
        if existing is None:
            item = {
                "id": new_id(up["key"], taken), "key": up["key"], "source": up["source"],
                "origin": "check", "first_seen_at": now_iso, "updated_at": now_iso,
                "user_changed_at": None, "closed_at": None,
                "close_reason": None, "sent": None,
            }
            for field in COPIED:
                item[field] = up[field]
            item["refs"] = up["refs"]
            item["draft"] = up["draft"]
            item["status"] = open_status(item)
            items.append(item)
            by_key[item["key"]] = item
            taken.add(item["id"])
            summary.new.append(item)
            continue

        user_acted = _after(existing.get("user_changed_at"), started_iso)
        new_activity = up["last_activity"] != existing.get("last_activity")
        new_round = existing["status"] in NEW_ROUND
        if existing["status"] in CLOSED:
            if not new_activity or user_acted:
                continue
            existing["closed_at"] = None
            existing["close_reason"] = None
            existing["sent"] = None
            summary.reopened.append(existing)
        else:
            summary.updated.append(existing)
        for field in COPIED:
            existing[field] = up[field]
        existing["refs"] = up["refs"] or existing.get("refs") or {}
        old_draft = existing.get("draft")
        keep_edit = old_draft and old_draft.get("edited") and (user_acted or not new_activity)
        keep_mailbox = old_draft and old_draft.get("gmail_draft_id") and up["draft"] is not None \
            and not up["draft"]["gmail_draft_id"]
        if new_round or (up["draft"] is not None and not keep_edit and not keep_mailbox):
            existing["draft"] = up["draft"]
        elif new_activity and old_draft and old_draft.get("gmail_draft_id"):
            old_draft["outdated"] = True
        existing["updated_at"] = now_iso
        if existing in summary.reopened:
            existing["status"] = open_status(existing)
        elif user_acted:
            pass
        elif existing["status"] == "waiting_on_you" and new_activity:
            existing["status"] = open_status(existing)
        elif existing["status"] in ("open", "awaiting_choice"):
            existing["status"] = open_status(existing)

    for closing in result.get("close", []):
        item = by_key.get(closing.get("key"))
        if item is None or item["status"] in CLOSED:
            continue
        item["status"] = "answered"
        item["close_reason"] = closing.get("reason", "answered")
        item["closed_at"] = now_iso
        item["updated_at"] = now_iso
        summary.closed.append(item)

    housekeeping(doc, parse_iso(now_iso))
    return summary


def housekeeping(doc, now) -> bool:
    """Retire quiet items and drop long-closed ones. Returns True if it changed."""
    changed = False
    keep_after = iso(now - timedelta(days=KEEP_CLOSED_DAYS))
    stale_before = iso(now - timedelta(days=STALE_AFTER_DAYS))
    now_iso = iso(now)
    kept = []
    for item in doc.get("items", []):
        status = item.get("status")
        if status in ("open", "awaiting_choice") and item.get("origin") == "check" \
                and (item.get("updated_at") or "") < stale_before:
            item["status"] = "stale"
            item["closed_at"] = now_iso
            item["close_reason"] = "no activity for %d days" % STALE_AFTER_DAYS
            changed = True
        if item.get("status") in CLOSED and (item.get("closed_at") or now_iso) < keep_after:
            changed = True
            continue
        kept.append(item)
    doc["items"] = kept
    return changed


def maybe_sent(item) -> bool:
    """A send went out to the service but never came back confirmed: it may have been posted."""
    return (item.get("sent") or {}).get("confirmed") is False


def find(doc, ref):
    for item in doc.get("items", []):
        if item["id"] == ref or item["key"] == ref:
            return item
    return None


def set_status(doc, ref, status, now_iso, reason=None):
    item = find(doc, ref)
    if item is None:
        raise KeyError(ref)
    item["status"] = status
    item["user_changed_at"] = now_iso
    item["updated_at"] = now_iso
    if status in CLOSED:
        item["closed_at"] = now_iso
        item["close_reason"] = reason or "you"
    else:
        item["closed_at"] = None
        item["close_reason"] = None
    return item


def visible(doc, include_closed=False):
    items = [item for item in doc.get("items", [])
             if include_closed or item.get("status") in ("open", "awaiting_choice", "waiting_on_you")]
    return sorted(items, key=lambda item: (
        URGENCY_ORDER.get(item.get("urgency"), 3),
        item.get("asked_at") or item.get("first_seen_at") or ""))


def kept_drafts(doc):
    """Threads whose Alfred mail draft still stands: key -> draft id. A thread gets a new draft
    only when its item was closed as answered, done or sent, which ends that round of the
    conversation."""
    return {item["key"]: item["draft"]["gmail_draft_id"] for item in doc.get("items", [])
            if (item.get("draft") or {}).get("gmail_draft_id") and item.get("status") not in NEW_ROUND}


def open_snapshot(doc):
    """What a check needs to know about items already on the list."""
    snapshot = []
    for item in doc.get("items", []):
        if item.get("status") in CLOSED:
            continue
        draft = item.get("draft") or {}
        snapshot.append({
            "key": item["key"], "source": item["source"], "kind": item["kind"],
            "status": item["status"], "title": item.get("title", ""),
            "last_activity": item.get("last_activity", ""), "refs": item.get("refs") or {},
            "draft": {"to": draft.get("to"), "text": draft.get("text", ""),
                      "based_on": draft.get("based_on", ""),
                      "gmail_draft_id": draft.get("gmail_draft_id", ""),
                      "edited": bool(draft.get("edited"))} if draft else None,
        })
    return snapshot
