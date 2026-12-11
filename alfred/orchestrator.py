"""Asking an orchestrator: the optional command Alfred runs when the session needs context its
sources cannot give, such as what the person decided or which work is in flight.

Off unless config.ini names ask_command; then nothing is called and nothing changes. The session
never runs a command itself: it writes its questions to out/ask.json, and at the end of its turn
Alfred runs ask_command once per question, with JSON on stdin (alfred.question.v1): a request
id, the question, and the item's source and link, plus the item's excerpt only when include_text
is on. A question must be about an item on the list. While questions wait, the watcher runs
reply_command, which prints JSON in one of two shapes: Alfred's own, a list of
{"request_id": ..., "reply": "<text>"}, or firstmate's `fm-inbox.sh receipts`
(fm-inbox-receipts.v1), whose pending and handled notes carry a request_id and a reply whose body
is the answer. Each answer is copied into the session folder
(replies/<request id>.json) and wakes the session. Alfred keeps the questions, not the answers,
in asks.json in the private state folder; a question waits at most a day.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import uuid
from datetime import timedelta

from alfred import merge
from alfred.jsonschema import load_schema, validate
from alfred.state import Store, iso, now_utc, read_json, write_json

COMMAND_TIMEOUT_SECONDS = 30
WAIT_HOURS = 24
QUOTE_CHARS = 40  # this much of a message's text, word for word, counts as quoting it
SHORT_QUOTE_CHARS = 15  # a shorter message counts as quoted when it appears whole, from this length
REPLY_LIMIT = 4000
FIRSTMATE_RECEIPTS = "fm-inbox-receipts.v1"


def ask_schema():
    schema = load_schema("ask.v1.json")
    return {k: v for k, v in schema.items() if not k.startswith("$") and k != "title"}


def _run(command, stdin_text=""):
    """Run a configured command; (exit code, stdout), with -1 when it could not run or timed out."""
    try:
        proc = subprocess.run(command, input=stdin_text.encode("utf-8"), stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=COMMAND_TIMEOUT_SECONDS)
    except (OSError, subprocess.SubprocessError):
        return -1, ""
    return proc.returncode, proc.stdout.decode("utf-8", errors="replace")


def _words(text) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def quotes(question, excerpt) -> bool:
    """Does the question repeat QUOTE_CHARS or more of the message's own text word for word, or
    all of a message shorter than that but at least SHORT_QUOTE_CHARS long?"""
    question, excerpt = _words(question), _words(excerpt)
    if len(excerpt) < QUOTE_CHARS:
        return len(excerpt) >= SHORT_QUOTE_CHARS and excerpt in question
    return any(excerpt[start:start + QUOTE_CHARS] in question
               for start in range(len(excerpt) - QUOTE_CHARS + 1))


def update_asks(paths, change):
    with Store(paths).state_lock().acquire(wait=10.0):
        asks = read_json(paths.asks_file, {})
        result = change(asks)
        write_json(paths.asks_file, asks)
        return result


def send(paths, cfg, ask_path, retry_allowed):
    """At the end of a turn: ask each question in out/ask.json. Returns (exit code, message) as a
    hook does: 2 sends the model back once to fix questions Alfred will not send."""
    store = Store(paths)
    if not cfg.ask_command:
        os.remove(str(ask_path))
        store.event("ask_ignored")
        return 0, "No orchestrator is set in config.ini, so Alfred asked nothing."
    try:
        asks = json.loads(ask_path.read_text(encoding="utf-8"))
    except ValueError:
        asks = None
    errors = validate(asks, ask_schema()) if asks is not None else ["out/ask.json is not JSON"]
    doc = store.load_items()
    for number, ask in enumerate(asks["asks"] if not errors else [], 1):
        item = merge.find(doc, ask["key"])
        if item is None:
            errors.append("question %d is about %s, which is not on the list; put it in "
                          "out/result.json first" % (number, ask["key"]))
        elif not cfg.ask_include_text and quotes(ask["question"], item.get("excerpt")):
            errors.append("question %d quotes the message; ask in your own words" % number)
    if errors:
        if retry_allowed:
            return 2, "Alfred did not send out/ask.json: %s. Fix it and write it again." % "; ".join(errors[:3])
        os.remove(str(ask_path))
        store.event("ask_rejected", error="; ".join(errors[:3])[:300])
        return 0, "Alfred did not ask your orchestrator: %s" % "; ".join(errors[:3])
    sent = failed = 0
    for ask in asks["asks"]:
        if _ask(paths, cfg, store, doc, ask):
            sent += 1
        else:
            failed += 1
    os.remove(str(ask_path))
    if failed:
        return 0, "Asked your orchestrator %d question(s); %d could not be sent (see events.jsonl)." % (
            sent, failed)
    return 0, "Asked your orchestrator %d question(s)." % sent


def _ask(paths, cfg, store, doc, ask) -> bool:
    request_id = "alfred-%s" % uuid.uuid4().hex[:16]
    item = merge.find(doc, ask["key"])
    question = {"schema": "alfred.question.v1", "request_id": request_id,
                "question": ask["question"], "source": item["source"], "link": item.get("link") or ""}
    if cfg.ask_include_text and item.get("excerpt"):
        question["excerpt"] = item["excerpt"]
    command = [word.replace("{request_id}", request_id) for word in cfg.ask_command]
    code, _ = _run(command, json.dumps(question, ensure_ascii=False))
    status = "waiting" if code == 0 else "failed"
    update_asks(paths, lambda asks: asks.setdefault("asks", {}).update({request_id: {
        "key": ask["key"], "question": ask["question"], "asked_at": iso(now_utc()), "status": status}}))
    store.event("asked", request=request_id, ok=code == 0, code=code)
    return code == 0


def _replies_in(printed, waiting) -> dict:
    """{request id: answer} for the waiting questions the reply command's JSON answers. It is
    either Alfred's own shape, a list of {"request_id", "reply": text}, or firstmate's receipts,
    whose pending and handled notes carry a request_id and a reply with the answer in its body."""
    if isinstance(printed, list):
        pairs = [(row.get("request_id"), row.get("reply")) for row in printed if isinstance(row, dict)]
    elif isinstance(printed, dict) and printed.get("schema") == FIRSTMATE_RECEIPTS:
        notes = [note for group in ("pending", "handled") for note in printed.get(group) or []
                 if isinstance(note, dict)]
        pairs = [(note.get("request_id"), note["reply"].get("body") if isinstance(note.get("reply"), dict)
                  else None) for note in notes]
    else:
        return {}
    found = {}
    for request_id, reply in pairs:
        if request_id in waiting and isinstance(reply, str) and reply.strip():
            found.setdefault(request_id, reply.strip()[:REPLY_LIMIT])
    return found


def collect(paths, cfg, now) -> list:
    """Run the reply command while questions wait; copy each new answer into the session folder.
    Returns the item keys that were answered."""
    def expire(asks):
        cutoff = iso(now - timedelta(hours=WAIT_HOURS))
        waiting = {}
        for request_id, ask in (asks.get("asks") or {}).items():
            if ask.get("status") != "waiting":
                continue
            if (ask.get("asked_at") or "") < cutoff:
                ask["status"] = "expired"
            else:
                waiting[request_id] = ask
        return waiting
    if not paths.asks_file.exists():
        return []
    waiting = update_asks(paths, expire)
    if not waiting or not cfg.reply_command:
        return []
    code, out = _run(cfg.reply_command)
    try:
        printed = json.loads(out) if code == 0 else None
    except ValueError:
        printed = None
    found = _replies_in(printed, set(waiting))
    if not found:
        return []
    folder = paths.session_work / "replies"
    folder.mkdir(parents=True, exist_ok=True)
    for request_id, reply in sorted(found.items()):
        ask = waiting[request_id]
        write_json(folder / ("%s.json" % request_id), {
            "request_id": request_id, "key": ask["key"], "question": ask["question"], "reply": reply})

    def answered(asks):
        for request_id in found:
            asks["asks"][request_id].update(status="answered", answered_at=iso(now))
    update_asks(paths, answered)
    Store(paths).event("answered", requests=sorted(found))
    return sorted(found)

