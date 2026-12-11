"""Send one approved chat reply on the person's behalf.

Called only from Alfred's app after the person presses the key to send that one message, with
the item exactly as it was on screen, or from `alfred send <id> --text '...'`, which the chat
session runs only after the person approved that exact command, text included, in the agent CLI's
prompt; that command sends only if the text equals the item's stored draft. If the stored draft
or its destination changed since, nothing is sent. The session gets the send tool and nothing else that writes, and the guard blocks any
call whose destination or text differs from what was approved, and any second send. Before
sending, the session re-reads the conversation and refuses if it moved on since the draft.
Afterwards Alfred trusts the tool log, not the model's account of it, and a send the guard let
through without a known result is reported as possibly sent, never offered again as unsent.
"""

from __future__ import annotations

import json
import re

from alfred import harness as harness_mod
from alfred import merge
from alfred import sources as sources_mod
from alfred.check import new_run_dir, prune_runs
from alfred.jsonschema import load_schema, validate
from alfred.paths import REPO_DIR
from alfred.state import Busy, DirLock, Hangup, Store, iso, now_utc, read_json, write_json
from alfred.text import has_open_question

SEND_PROMPT = ("Read ./SEND.md in this folder and follow it exactly. Return only the JSON result "
               "it describes.")
SEND_TIMEOUT = 300


class SendResult:
    def __init__(self, outcome, message, permalink=""):
        self.outcome = outcome
        self.message = message
        self.permalink = permalink


def _schema():
    schema = load_schema("send-result.v1.json")
    return {k: v for k, v in schema.items() if not k.startswith("$") and k != "title"}


def _permalink(result, calls):
    if result and result.get("permalink", "").startswith("https://"):
        return result["permalink"]
    for call in calls:
        match = re.search(r"https://[^\s\"'\\]+", call.result or "")
        if match:
            return match.group(0)
    return ""


def approval(item):
    """What the person says yes to: the conversation, the thread and the exact text."""
    refs = item.get("refs") or {}
    draft = item.get("draft") or {}
    return refs.get("channel_id") or "", refs.get("thread_ts") or "", draft.get("text") or ""


def plan(item, found):
    """Work out payload and guard rules for one send, or raise ValueError."""
    params = found.server.get("send_params") or {}
    send, read_thread, read_conv = (params.get("send"), params.get("read_thread"),
                                    params.get("read_conversation"))
    if not send:
        raise ValueError("%s cannot send yet" % found.source.title)
    channel, thread, text = approval(item)
    if not channel:
        raise ValueError("this item does not say which conversation to reply in")
    key = (item.get("key") or "").split(":")
    if len(key) != 3 or key[1] != channel or thread not in ("", key[2]):
        raise ValueError("the reply's destination does not match the conversation it answers")
    tools = {"send": found.name(send["tool"])}
    rules = {tools["send"]: {
        "equals": {send["to"]: channel, send["thread"]: thread or None, send["text"]: text},
        "allowed_keys": [send["to"], send["thread"], send["text"]],
        "max_calls": 1,
    }}
    if thread and read_thread:
        tools["read_thread"] = found.name(read_thread["tool"])
        rules[tools["read_thread"]] = {"equals": {read_thread["to"]: channel, read_thread["thread"]: thread}}
    if read_conv:
        tools["read_conversation"] = found.name(read_conv["tool"])
        rules[tools["read_conversation"]] = {"equals": {read_conv["to"]: channel}}
    payload = {"to": channel, "thread": thread, "text": text,
               "based_on": (item.get("draft") or {}).get("based_on", ""), "tools": tools}
    return payload, rules, send


def send_item(paths, cfg, shown, cancel=None) -> SendResult:
    """Send the reply of `shown`, the item exactly as the person saw it when they said yes."""
    store = Store(paths)
    item = merge.find(store.load_items(), shown["id"])
    if item is None:
        return SendResult("error", "No item %s." % shown["id"])
    draft = item.get("draft") or {}
    if merge.maybe_sent(item):
        return SendResult("unknown", "Not sent: an earlier send of this reply may already have gone. "
                                     "Check the conversation, then send it yourself if it is not there.")
    if item.get("status") != "awaiting_choice" or not merge.sends(draft) or not draft.get("text"):
        return SendResult("error", "This item has no Slack reply waiting for your choice.")
    if approval(item) != approval(shown):
        return SendResult("changed", "Not sent: the draft or where it goes changed since it was "
                                     "shown. Here it is again.")
    if has_open_question(draft["text"]):
        return SendResult("error", "The draft still has a question for you. Change the message first.")
    adapter = harness_mod.get(cfg.harness)
    cache = read_json(paths.tools_cache, None) or {}
    tools = cache.get("tools") or []
    source = sources_mod.load_all(REPO_DIR).get(item["source"])
    if source is None:
        return SendResult("error", "No source %r." % item["source"])
    found, problems = sources_mod.resolve(source, tools, adapter,
                                          cfg.sources.get(item["source"]).tools
                                          if item["source"] in cfg.sources else {})
    if found is None:
        return SendResult("error", "Cannot send: %s. Run `alfred doctor`." % "; ".join(problems))
    try:
        payload, tool_rules, send = plan(shown, found)
    except ValueError as exc:
        return SendResult("error", "Cannot send: %s." % exc)

    try:
        lock = DirLock(paths.state_dir / "send.lock", stale_after=SEND_TIMEOUT + 60).acquire(wait=1.0)
    except Busy:
        return SendResult("error", "Another send is still running; try again in a moment.")
    with lock:
        run_dir = new_run_dir(paths, "send")
        (run_dir / "SEND.md").write_text((REPO_DIR / "instructions" / "send.md").read_text(encoding="utf-8"),
                                         encoding="utf-8")
        write_json(run_dir / "payload.json", payload)
        rules = {adapter.READ_TOOL: {"path_prefix": str(run_dir)}}
        structured = getattr(adapter, "STRUCTURED_TOOL", None)
        if structured:
            rules[structured] = {}
        rules.update(tool_rules)
        write_json(run_dir / "guard-rules.json", {
            "allow": rules, "counter_file": str(run_dir / "guard-counts.json"),
            "log_file": str(run_dir / "guard.log")})
        allow = [tool for tool in sorted(rules) if tool != structured]
        deny = sorted(t for t in tools if adapter.is_connection_tool(t) and t not in rules)
        approved_at = iso(now_utc())

        def pending(doc):
            merge.set_status(doc, item["id"], "waiting_on_you", approved_at)["sent"] = {
                "at": approved_at, "permalink": "", "approved_at": approved_at, "confirmed": False}
        store.update_items(pending)
        interrupted = None
        try:
            outcome = adapter.run(run_dir, SEND_PROMPT, allow=allow, deny=deny,
                                  guard_rules=run_dir / "guard-rules.json", schema=_schema(),
                                  model=cfg.model, timeout=SEND_TIMEOUT, cancel=cancel)
        except KeyboardInterrupt as exc:
            outcome = harness_mod.Outcome(ok=False, error="stopped")
            interrupted = exc
        result = settle(store, item, payload, send, outcome, approved_at, run_dir)
        prune_runs(paths)
    if isinstance(interrupted, Hangup):
        raise interrupted
    return result


def send_approved(paths, cfg, ref, text) -> SendResult:
    """`alfred send`: send item ref's reply if text is exactly its stored draft. The session runs
    this only after the person approved the command, which shows the text, in the CLI's prompt."""
    item = merge.find(Store(paths).load_items(), ref)
    if item is None:
        return SendResult("error", "No item %s." % ref)
    if text != (item.get("draft") or {}).get("text"):
        return SendResult("changed", "Not sent: that text is not the reply Alfred holds for %s. Show "
                                     "the person the stored draft and ask again." % item["id"])
    return send_item(paths, cfg, item)


def let_through(run_dir, tool) -> bool:
    """Did the guard allow a call to tool in this session? Then it may have happened."""
    log = run_dir / "guard.log"
    if not log.exists():
        return False
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("tool") == tool and entry.get("allowed"):
            return True
    return False


def settle(store, item, payload, send, outcome, approved_at, run_dir) -> SendResult:
    """Replace the "may already have gone" record written before the session started with what
    the tool log shows: sent, not sent, or still unknown."""
    sent_calls = [c for c in outcome.tool_calls if c.name == payload["tools"]["send"] and c.ok]
    result = outcome.structured
    if result is not None and validate(result, _schema()):
        result = None
    now_iso = iso(now_utc())
    if sent_calls:
        call = sent_calls[0]
        exact = (call.input.get(send["text"]) == payload["text"]
                 and call.input.get(send["to"]) == payload["to"]
                 and (call.input.get(send["thread"]) or "") == payload["thread"])
        permalink = _permalink(result, sent_calls)

        def mark(doc):
            target = merge.find(doc, item["id"])
            merge.set_status(doc, item["id"], "sent", now_iso, reason="sent for you")
            target["sent"] = {"at": now_iso, "permalink": permalink, "approved_at": approved_at,
                              "confirmed": True}
        store.update_items(mark)
        store.event("sent", item=item["id"], source=item["source"], to=payload["to"],
                    thread=payload["thread"], text=call.input.get(send["text"], ""),
                    permalink=permalink, approved_at=approved_at, matches_approval=exact)
        if not exact:
            return SendResult("sent", "Sent, but it differs from what you approved. Check the "
                                      "conversation.", permalink)
        return SendResult("sent", "Sent.", permalink)

    if let_through(run_dir, payload["tools"]["send"]):
        store.event("send_unknown", item=item["id"], error=(outcome.error or "")[:200])
        return SendResult("unknown", "It may have been sent: the send started but Alfred could not "
                                     "confirm it. Check the conversation before sending it yourself.")

    def unsent(doc):
        target = merge.find(doc, item["id"])
        if target is None or (target.get("sent") or {}).get("approved_at") != approved_at:
            return
        target["sent"] = None
        if target["status"] == "waiting_on_you" and target.get("user_changed_at") == approved_at:
            merge.set_status(doc, item["id"], "awaiting_choice", now_iso)
    store.update_items(unsent)
    if not outcome.ok:
        store.event("send_failed", item=item["id"], error=outcome.error[:200])
        return SendResult("error", "Not sent: %s" % outcome.error)
    if result is None:
        store.event("send_failed", item=item["id"], error="no valid result")
        return SendResult("error", "Not sent: the send session returned no valid result.")
    note = (result.get("note") or "").strip()[:120]
    if result["outcome"] == "stale":
        store.event("send_stale", item=item["id"])
        return SendResult("stale", "Not sent: the conversation moved on since the draft%s. The next "
                                   "check will redraft it." % (" (%s)" % note if note else ""))
    if result["outcome"] == "already_answered":
        store.update_items(lambda doc: merge.set_status(doc, item["id"], "answered", now_iso,
                                                        reason="answered"))
        store.event("send_skipped", item=item["id"], reason="already answered")
        return SendResult("already_answered", "Not sent: you already replied there. Closed it.")
    store.event("send_failed", item=item["id"], error=note or result["outcome"])
    if result["outcome"] == "sent":
        return SendResult("error", "Not sent: the session said it sent, but no send went through.")
    return SendResult("error", "Not sent%s." % (": " + note if note else ""))
