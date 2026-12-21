"""Apply a check's result to the list and its dates, and the person's own actions.

The person's actions win: anything they did after a check started is not undone by that check.
"""

from __future__ import annotations

import hashlib
from datetime import timedelta

from alfred import dates, sources
from alfred.state import iso, parse_iso, parse_moment
from alfred.text import draft_text, has_open_question, trim

OPEN = ("open", "awaiting_choice", "waiting_on_you")
CLOSED = ("done", "dismissed", "answered", "sent", "stale")
NEW_ROUND = ("answered", "done", "sent")
URGENCY_ORDER = {"now": 0, "today": 1, "later": 2}
KEEP_CLOSED_DAYS = 14
STALE_AFTER_DAYS = 14
ID_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"
LIMITS = {"key": 300, "title": 200, "why": 240, "from": 120, "where": 160, "excerpt": 400,
          "link": 1000, "last_activity": 120}
DRAFT_LIMIT = 6000
BRIEF_LIMIT = 800
MAX_FACTS = 8
MESSAGE_LIMIT = 8000
MAX_MESSAGES = 20
COPIED = ("kind", "urgency", "title", "why", "from", "where", "excerpt", "link", "asked_at",
          "last_activity")


class Summary:
    def __init__(self):
        self.new = []
        self.updated = []
        self.reopened = []
        self.closed = []


def clean_upsert(up) -> dict:
    out = {key: trim(up.get(key), limit) for key, limit in LIMITS.items()}
    asked = parse_moment(up.get("asked_at"))
    out["asked_at"] = iso(asked) if asked else ""
    out["source"] = str(up.get("source", ""))
    out["kind"] = up.get("kind")
    out["urgency"] = up.get("urgency")
    out["refs"] = {str(k): trim(v, 200) for k, v in (up.get("refs") or {}).items()
                   if isinstance(v, (str, int, float))}
    out["research"] = clean_research(up.get("research"))
    out["messages"] = clean_messages(up.get("messages"))
    draft = up.get("draft") or {}
    text = draft_text(trim(draft.get("text"), DRAFT_LIMIT))
    if text:
        out["draft"] = {
            "text": text,
            "to": reply_to(up),
            "audience": "internal" if draft.get("audience") == "internal" else "external",
            "based_on": trim(draft.get("based_on"), 120),
            "needs_input": has_open_question(text),
            "gmail_draft_id": trim(draft.get("gmail_draft_id"), 200),
            "recipients": [trim(r, 200) for r in draft.get("recipients") or []][:50],
            "subject": trim(draft.get("subject"), 300),
            "url": trim(draft.get("url"), 1000),
            "edited": False,
        }
    else:
        out["draft"] = None
    return out


def reply_to(up) -> str:
    """Where an upsert's draft goes: through the source its item came from, or "none"."""
    return "none" if (up.get("draft") or {}).get("to", "none") == "none" else str(up.get("source", ""))


def clean_messages(messages) -> list:
    """The conversation as the source gave it, oldest first: the newest MAX_MESSAGES, each one's
    sender, recipients, time (ISO 8601 UTC, or empty when unreadable) and text, trimmed, and
    whether it is the message that asks."""
    out = []
    for message in (messages or [])[-MAX_MESSAGES:]:
        if not isinstance(message, dict):
            continue
        sent = parse_moment(message.get("at"))
        out.append({"from": trim(message.get("from"), LIMITS["from"]),
                    "to": trim(message.get("to"), LIMITS["where"]), "at": iso(sent) if sent else "",
                    "text": trim(message.get("text"), MESSAGE_LIMIT), "asks": bool(message.get("asks"))})
    return out


def clean_research(research):
    """What research found for an item (see alfred/research.py), trimmed, or None."""
    research = research or {}
    facts = [{"text": trim(fact.get("text"), 300), "link": trim(fact.get("link"), 1000),
              "internal": bool(fact.get("internal")), "value": trim(fact.get("value"), 200)}
             for fact in (research.get("facts") or [])[:MAX_FACTS] if isinstance(fact, dict)]
    out = {"brief": trim(research.get("brief"), BRIEF_LIMIT), "facts": facts,
           "warnings": [trim(warning, 400) for warning in research.get("warnings") or []][:MAX_FACTS]}
    return out if out["brief"] or facts or out["warnings"] else None


def without_warnings(research):
    """What research found for an item whose draft was replaced: its warnings described the old
    draft, so they go."""
    return clean_research(dict(research or {}, warnings=[]))


def new_id(key, taken) -> str:
    digest = hashlib.sha1(key.encode("utf-8")).digest()
    chars = "".join(ID_ALPHABET[b % len(ID_ALPHABET)] for b in digest)
    for length in range(3, len(chars) + 1):
        candidate = chars[:length]
        if candidate not in taken:
            return candidate
    raise ValueError("cannot make a unique id")


def sends(draft) -> bool:
    """Is this a reply Alfred sends after the person's yes, through the chat source it is for?"""
    return sources.delivery((draft or {}).get("to")) == sources.SENDS


def in_mailbox(draft) -> bool:
    """Is this a reply drafted in the person's mailbox, through the mail source it is for?"""
    return sources.delivery((draft or {}).get("to")) == sources.MAILBOX


def open_status(item) -> str:
    draft = item.get("draft") or {}
    if sends(draft) and draft.get("text"):
        return "awaiting_choice"
    return "open"


def acted_on(item) -> tuple:
    """What the person acts on in an item: a change to it counts the item as updated."""
    draft = item.get("draft") or {}
    return item.get("status"), item.get("urgency"), draft.get("text"), bool(draft.get("outdated"))


def same_moment(one, other) -> bool:
    """Do two last_activity values name the same moment? Times compare as times, however they
    are written; anything else, such as a message id, compares as written."""
    one_at, other_at = parse_moment(one), parse_moment(other)
    if one_at and other_at:
        return one_at == other_at
    return (one or "") == (other or "")


def _after(stamp, moment_iso) -> bool:
    return bool(stamp) and stamp > moment_iso


def apply_result(doc, result, started_iso, now_iso, refresh=False) -> Summary:
    """Merge a check's result into the list. An item the person closed comes back only with
    newer activity than it had; a draft they edited stays unless the conversation moved on, and
    in a refresh, which reads every open item again, it always stays, marked out of date when
    the conversation moved on. An open item goes stale
    after STALE_AFTER_DAYS without newer activity, however often it is refreshed."""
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
            item["messages"] = up["messages"]
            item["draft"] = up["draft"]
            item["research"] = up["research"]
            item["status"] = open_status(item)
            item["asked"] = new_asked(now_iso)
            items.append(item)
            by_key[item["key"]] = item
            taken.add(item["id"])
            summary.new.append(item)
            continue

        user_acted = _after(existing.get("user_changed_at"), started_iso)
        new_activity = not same_moment(up["last_activity"], existing.get("last_activity"))
        new_round = existing["status"] in NEW_ROUND
        reopened = existing["status"] in CLOSED
        before = acted_on(existing)
        if reopened:
            if not new_activity or user_acted:
                continue
            existing["closed_at"] = None
            existing["close_reason"] = None
            existing["sent"] = None
            existing["asked"] = new_asked(now_iso)
            items.remove(existing)
            items.append(existing)
            summary.reopened.append(existing)
        for field in COPIED:
            if new_activity or field != "last_activity":
                existing[field] = up[field]
        existing["refs"] = up["refs"] or existing.get("refs") or {}
        existing["messages"] = up["messages"] or ([] if new_activity else existing.get("messages") or [])
        old_draft = existing.get("draft")
        keep_edit = old_draft and old_draft.get("edited") and (refresh or user_acted or not new_activity)
        replaced = new_round or (up["draft"] is not None and not keep_edit)
        if replaced:
            existing["draft"] = up["draft"]
        elif new_activity and old_draft and (old_draft.get("gmail_draft_id") or refresh and keep_edit):
            old_draft["outdated"] = True
        if replaced and up["research"] is None:
            existing["research"] = without_warnings(existing.get("research"))
        elif up["research"] is not None:
            if not replaced:  # a warning about the draft that stays, stays with it
                kept = (existing.get("research") or {}).get("warnings") or []
                up["research"]["warnings"] = kept + [w for w in up["research"]["warnings"] if w not in kept]
            existing["research"] = up["research"]
        if new_activity:
            existing["updated_at"] = now_iso
        if reopened:
            existing["status"] = open_status(existing)
        elif user_acted:
            pass
        elif existing["status"] == "waiting_on_you" and new_activity:
            existing["status"] = open_status(existing)
        elif existing["status"] in ("open", "awaiting_choice"):
            existing["status"] = open_status(existing)
        if not reopened and (new_activity or acted_on(existing) != before):
            summary.updated.append(existing)

    for closing in result.get("close", []):
        item = by_key.get(closing.get("key"))
        if item is None or item["status"] in CLOSED:
            continue
        item["status"] = "answered"
        item["close_reason"] = closing.get("reason", "answered")
        item["closed_at"] = now_iso
        item["updated_at"] = now_iso
        summary.closed.append(item)

    dates.apply(doc, result)
    for item in items:
        track(item, now_iso)
    housekeeping(doc, parse_iso(now_iso))
    return summary


def housekeeping(doc, now) -> bool:
    """Retire quiet items, drop long-closed ones and passed dates, and keep each open item's
    draft as the screen shows it and its asked time in the one form readers parse, whichever
    version of Alfred stored it. Returns True if it changed."""
    changed = dates.drop_passed(doc, now)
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
        draft = item.get("draft") or {}
        shown = draft_text(draft.get("text"))
        if item.get("status") in OPEN and shown != (draft.get("text") or ""):
            draft["text"] = shown
            changed = True
        asked = parse_moment(item.get("asked_at"))
        asked_at = iso(asked) if asked else ""
        if item.get("status") in OPEN and asked_at != (item.get("asked_at") or ""):
            item["asked_at"] = asked_at
            changed = True
        kept.append(item)
    doc["items"] = kept
    return changed


def maybe_sent(item) -> bool:
    """A send went out to the service but never came back confirmed: it may have been posted."""
    return (item.get("sent") or {}).get("confirmed") is False


def waiting_on(item):
    """What an open item waits on, for reminders. "choice": a chat reply waits for the person to
    choose who sends it. "your_reply": they said they would send it themselves. "gmail_draft": a
    mail draft of Alfred's is in their mailbox (in whichever mail source; the name stays); a check never reads it, so all it can know is that
    no reply from them has shown up in the thread. "you": anything else they need to act on,
    including a reply that may have been sent. None when it waits on nothing: closed, or kept
    only for their information."""
    status = item.get("status")
    if status not in OPEN:
        return None
    if maybe_sent(item):
        return "you"
    if status == "awaiting_choice":
        return "choice"
    if status == "waiting_on_you":
        return "your_reply"
    if item.get("kind") == "fyi":
        return None
    draft = item.get("draft") or {}
    if in_mailbox(draft) and draft.get("gmail_draft_id"):
        return "gmail_draft"
    return "you"


def new_asked(start_iso) -> dict:
    """What Alfred remembers about putting one item in front of the person, for one round of a
    conversation: when they first saw it, when they were last told about it, what it waits on and
    since when, and how many reminders it had (step counts those since the wait began)."""
    return {"first_shown_at": start_iso, "last_told_at": None, "waiting_on": None,
            "waiting_since": start_iso, "step": 0, "nudges": 0}


def track(item, now_iso) -> dict:
    """Keep the item's `asked` record in step with what it waits on. A different wait starts the
    reminder steps again from now."""
    asked = item.get("asked")
    if not isinstance(asked, dict):
        asked = item["asked"] = new_asked(item.get("first_seen_at") or now_iso)
        asked["waiting_on"] = waiting_on(item)
    current = waiting_on(item)
    if current != asked.get("waiting_on"):
        asked.update(waiting_on=current, waiting_since=now_iso, step=0)
    return asked


def mark_told(doc, ref, now_iso) -> None:
    """The person was just shown this item, so the next reminder counts from now."""
    item = find(doc, ref)
    if item is not None:
        track(item, now_iso)["last_told_at"] = now_iso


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
    track(item, now_iso)
    return item


def reminded(item) -> int:
    """How many times Alfred has reminded the person of this item in this round."""
    return int((item.get("asked") or {}).get("nudges") or 0)


def visible(doc, include_closed=False):
    """The list as shown: open items by urgency, and within an urgency the ones Alfred has
    reminded the person of first."""
    items = [item for item in doc.get("items", [])
             if include_closed or item.get("status") in OPEN]
    return sorted(items, key=lambda item: (
        URGENCY_ORDER.get(item.get("urgency"), 3),
        0 if reminded(item) else 1,
        item.get("asked_at") or item.get("first_seen_at") or ""))


def checklist(doc):
    """What is open for the person, in the order that numbers each item wherever it is named:
    the app, the session and `alfred list` give an item its place here as its number. It is the
    order the open items were first shown, so a new or reopened one joins at the end, and items
    shown together keep the order the result listed them in. The app may show the rows in
    another order; their numbers stay these."""
    return sorted((item for item in doc.get("items", []) if item.get("status") in OPEN),
                  key=lambda item: (item.get("asked") or {}).get("first_shown_at")
                  or item.get("first_seen_at") or "")


def apply_actions(doc, actions, now_iso) -> list:
    """Apply the actions the person chose in the session; each closes its item, which leaves the
    checklist and is not reminded again. acknowledge: nothing to do, dismissed. respond: done;
    a mail reply only once its draft is in the mailbox, a Slack reply only once sent (else it
    stays). myself: they write and send it themselves, done. Returns (item, what Alfred did)."""
    done = []
    for action in actions:
        item = find(doc, action.get("key"))
        if item is None or item.get("status") not in OPEN:
            continue
        draft = item.get("draft") or {}
        if action.get("action") == "acknowledge":
            set_status(doc, item["key"], "dismissed", now_iso, reason="acknowledged")
            done.append((item, "acknowledged"))
        elif action.get("action") == "myself":
            set_status(doc, item["key"], "done", now_iso, reason="you send it yourself")
            done.append((item, "yours to send"))
        elif in_mailbox(draft) and not draft.get("gmail_draft_id"):
            done.append((item, "kept: no mail draft was written"))
        elif sends(draft):
            done.append((item, "kept: not sent"))
        else:
            set_status(doc, item["key"], "done", now_iso, reason="responded")
            done.append((item, "responded"))
    return done


def kept_drafts(doc):
    """Threads whose Alfred mail draft still stands: key -> draft id. A thread gets a new draft
    only when its item was closed as answered, done or sent, which ends that round of the
    conversation."""
    return {item["key"]: item["draft"]["gmail_draft_id"] for item in doc.get("items", [])
            if (item.get("draft") or {}).get("gmail_draft_id") and item.get("status") not in NEW_ROUND}


def open_snapshot(doc):
    """What a check needs to know about items already on the list, with each one's number on
    the person's checklist (None once they chose an action for it)."""
    numbers = {item["key"]: number for number, item in enumerate(checklist(doc), 1)}
    snapshot = []
    for item in doc.get("items", []):
        if item.get("status") in CLOSED:
            continue
        draft = item.get("draft") or {}
        snapshot.append({
            "id": item["id"], "key": item["key"], "source": item["source"], "kind": item["kind"],
            "number": numbers.get(item["key"]), "urgency": item.get("urgency"),
            "from": item.get("from", ""), "where": item.get("where", ""),
            "status": item["status"], "title": item.get("title", ""),
            "last_activity": item.get("last_activity", ""), "refs": item.get("refs") or {},
            "draft": {"to": draft.get("to"), "text": draft.get("text", ""),
                      "based_on": draft.get("based_on", ""),
                      "gmail_draft_id": draft.get("gmail_draft_id", ""),
                      "edited": bool(draft.get("edited"))} if draft else None,
        })
    return snapshot
