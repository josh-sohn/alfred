"""Writing a reply on the person's request: a fresh draft of one reply (`alfred redraft`, and the
app's "Change the message" for a draft already in the mailbox or with no session to ask), and
creating the mail draft the app showed them (the app's "Create the draft for you").

Creating the shown draft is one session that may make exactly one call, the create call, with
exactly the recipients, subject and text on screen and the message the item answers; the guard
blocks anything else, and nothing is written if the stored draft changed since it was shown.

A check never writes a mail draft. A fresh draft of a reply already in the mailbox is the one
path that may read or update one, and only as Alfred's own code decides, never the model:

1. A first session re-reads the conversation and, for mail, fetches the item's draft. It has no
   tool that writes. It returns the new text.
2. Alfred compares the draft as the tool log shows it with what Alfred last wrote there: body,
   recipients, cc, bcc, attachments and subject. Only when all of it is still Alfred's own does
   the draft get updated in place. When anything differs or cannot be told, the draft is the
   person's: Alfred leaves it alone and writes a new draft beside it. When the draft could not
   be read at all, or is gone, nothing changes and the person is offered a new draft instead.
3. A second session may make exactly one write, the one Alfred chose, with exactly the values
   Alfred chose; the guard blocks anything else. What happened is read from the tool log.

For Slack, and for mail with no draft in the mailbox yet, the first session is the only one and
nothing is written anywhere but the list: the new text waits for the person's choice. Nothing
is ever sent. A redraft holds the check lock, so no check changes the list meanwhile. The
person's note stays in the private state folder: on the item and in the run folder the session
reads, never in an event or a notice.
"""

from __future__ import annotations

import re
import unicodedata

from alfred import harness as harness_mod
from alfred import merge
from alfred import sources as sources_mod
from alfred.check import json_answers, new_run_dir, prune_runs, style_text
from alfred.jsonschema import load_schema, validate
from alfred.paths import REPO_DIR
from alfred.send import let_through
from alfred.state import Busy, DirLock, Hangup, Store, iso, now_utc, read_json, write_json
from alfred.text import clean, draft_text, has_open_question

PROMPT = ("Read ./REDRAFT.md in this folder and follow it exactly. Return only the JSON result it "
          "describes.")
WRITE_PROMPT = "Read ./WRITE.md in this folder and follow it exactly."
TIMEOUT = 300
EMAIL = re.compile(r"[^\s<>@,]+@[^\s<>@,]+")


class RedraftResult:
    """outcome: updated, beside, new or list when the list changed; unchanged, error or
    unknown when it did not. offer_new: the draft could not be read, so a new one may be
    written beside it if the person says so. text: the new reply, when it is only in the list."""

    def __init__(self, outcome, message, offer_new=False, text=""):
        self.outcome = outcome
        self.message = message
        self.offer_new = offer_new
        self.text = text

    @property
    def ok(self):
        return self.outcome in ("updated", "beside", "new", "list")


def _schema():
    schema = load_schema("redraft-result.v1.json")
    return {k: v for k, v in schema.items() if not k.startswith("$") and k != "title"}


def _private(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o600)


def _rules(adapter, run_dir, tools, structured):
    allow = {adapter.READ_TOOL: {"path_prefix": str(run_dir)}}
    if structured and getattr(adapter, "STRUCTURED_TOOL", None):
        allow[adapter.STRUCTURED_TOOL] = {}
    allow.update(tools)
    write_json(run_dir / "guard-rules.json", {
        "allow": allow, "counter_file": str(run_dir / "guard-counts.json"),
        "log_file": str(run_dir / "guard.log")})
    return allow


def _session(adapter, cfg, run_dir, prompt, rules, all_tools, schema, cancel):
    structured = getattr(adapter, "STRUCTURED_TOOL", None)
    allow = [tool for tool in sorted(rules) if tool != structured]
    deny = sorted(t for t in all_tools if adapter.is_connection_tool(t) and t not in rules)
    return adapter.run(run_dir, prompt, allow=allow, deny=deny, guard_rules=run_dir / "guard-rules.json",
                       schema=schema, model=cfg.model, timeout=TIMEOUT, cancel=cancel)


# What the fetched mail draft holds, and whether it is still Alfred's own.

def _addresses(values):
    values = values if isinstance(values, list) else [values] if values else []
    found = set()
    for value in values:
        if isinstance(value, dict):
            value = value.get("email") or value.get("address") or ""
        found.update(address.lower() for address in EMAIL.findall(str(value)))
    return found


def _quote_block(rest) -> bool:
    """Gmail's quoted history under a reply: an "On ... wrote:" line, then only quoted lines."""
    lines = [line for line in rest.split("\n") if line.strip()]
    return bool(lines) and lines[0].rstrip().endswith("wrote:") and all(
        line.startswith(">") for line in lines[1:])


def fetched_draft(calls, tool, args):
    """The draft as the tool log shows it, from the one fetch the guard allowed (exactly args):
    a dict of its fields, {} when it was read but its fields cannot be told, or None when the
    read failed or never happened."""
    for call in calls:
        if call.name != tool or call.input != args or not call.ok:
            continue
        for answer in json_answers(call.result):
            for candidate in (answer, answer.get("message")):
                if isinstance(candidate, dict) and ("plaintextBody" in candidate or "toRecipients" in candidate):
                    return candidate
        return {}
    return None


def still_alfreds(fields, draft):
    """(own, rest): own when the draft holds exactly what Alfred last wrote, with nothing the
    person added; rest is Gmail's quoted history under Alfred's text, kept on an update. The
    fetch asks for every populated field, so a field that is absent is empty. A character this
    Python does not know, which Alfred never writes, is the person's."""
    if not fields or "plaintextBody" not in fields:
        return False, ""
    if any(unicodedata.category(char) == "Cn" for char in str(fields["plaintextBody"])):
        return False, ""
    body, mine = draft_text(fields.get("plaintextBody")), draft_text(draft.get("text"))
    if not mine:
        return False, ""
    if body == mine:
        rest = ""
    elif body.startswith(mine + "\n") and _quote_block(body[len(mine):]):
        rest = body[len(mine):]
    else:
        return False, ""
    to = _addresses(fields.get("toRecipients"))
    if not to or to != _addresses(draft.get("recipients")):
        return False, ""
    for empty in ("ccRecipients", "bccRecipients", "attachments", "attachmentIds"):
        if fields.get(empty):
            return False, ""
    if draft.get("subject") and fields.get("subject") != draft["subject"]:
        return False, ""
    return True, rest


# The two sessions.

def _payload(item, note, calls):
    return {"source": item["source"], "title": item.get("title", ""), "from": item.get("from", ""),
            "where": item.get("where", ""), "why": item.get("why", ""),
            "excerpt": item.get("excerpt", ""), "current_draft": (item.get("draft") or {}).get("text", ""),
            "note": note, "calls": calls}


def _read_session(paths, cfg, adapter, all_tools, item, note, calls, rules, cancel):
    """Run the first session; return (result, outcome, "") or (None, outcome, why) when it gave
    nothing to use."""
    run_dir = new_run_dir(paths, "redraft")
    instructions = REPO_DIR / "instructions"
    _private(run_dir / "REDRAFT.md", (instructions / "redraft.md").read_text(encoding="utf-8"))
    _private(run_dir / "DRAFTING.md", (instructions / "drafting.md").read_text(encoding="utf-8"))
    _private(run_dir / "STYLE.md", style_text(paths))
    _private(run_dir / "PREFERENCES.md", paths.preferences_file.read_text(encoding="utf-8")
             if paths.preferences_file.exists() else "The person has not written any preferences yet.")
    write_json(run_dir / "payload.json", _payload(item, note, calls))
    allow = _rules(adapter, run_dir, rules, structured=True)
    outcome = _session(adapter, cfg, run_dir, PROMPT, allow, all_tools, _schema(), cancel)
    if not outcome.ok:
        return None, outcome, "Nothing changed: %s." % (outcome.error or "the session failed")
    result = outcome.structured
    if result is None or validate(result, _schema()):
        return None, outcome, "Nothing changed: the session returned no valid result."
    if result["outcome"] != "ok" or not draft_text(result.get("text")):
        note_text = (result.get("note") or "").strip()[:120]
        return None, outcome, "Nothing changed%s." % (": " + note_text if note_text else "")
    return result, outcome, ""


def _write_session(paths, cfg, adapter, all_tools, tool, args, required, cancel=None):
    """Run the session that makes the one write; return (call or None, let_through, interrupt)."""
    run_dir = new_run_dir(paths, "redraft-write")
    _private(run_dir / "WRITE.md", (REPO_DIR / "instructions" / "redraft-write.md").read_text(encoding="utf-8"))
    write_json(run_dir / "payload.json", {"tool": tool, "input": args})
    rule = {"equals": {key: (value if value not in ("", []) else None) for key, value in args.items()},
            "allowed_keys": sorted(args), "max_calls": 1}
    if required:
        rule["nonempty"] = [required]
    allow = _rules(adapter, run_dir, {tool: rule}, structured=False)
    interrupted = None
    try:
        outcome = _session(adapter, cfg, run_dir, WRITE_PROMPT, allow, all_tools, None, cancel)
    except KeyboardInterrupt as exc:
        outcome = harness_mod.Outcome(ok=False, error="stopped")
        interrupted = exc
    calls = [c for c in outcome.tool_calls if c.name == tool and c.ok]
    return (calls[0] if calls else None), let_through(run_dir, tool), interrupted


# The parts for each source.

def _mail_plan(item, found, result, fetched):
    """Decide the one write: (mode, tool, args, required, text) or raise ValueError. fetched is
    the item's draft as read, or None when there is none to update. Mode "list" makes no write:
    with no draft in the mailbox yet, only "Create the draft for you" puts one there."""
    params = found.server.get("redraft_params") or {}
    draft = item.get("draft") or {}
    text = draft_text(result.get("text"))
    to = [str(v).strip() for v in result.get("to") or [] if EMAIL.fullmatch(str(v).strip())]
    if not to or len(to) != len(result.get("to") or []) or len(to) > 50:
        raise ValueError("the new draft has no clear recipients")
    subject = (result.get("subject") or "").strip()[:300]
    if fetched is not None:
        own, rest = still_alfreds(fetched, draft)
        if own:
            spec = params["update"]
            return "updated", found.name(spec["tool"]), {
                spec["id"]: draft["gmail_draft_id"], spec["to"]: to,
                spec["subject"]: fetched.get("subject") or subject, spec["body"]: text + rest}, None, text
    reply_to = (result.get("reply_to") or (item.get("refs") or {}).get("message_id") or "").strip()
    if not reply_to:
        raise ValueError("Alfred cannot tell which message the new draft answers")
    spec = params["create"]
    mode = "beside" if draft.get("gmail_draft_id") else "list"
    return mode, found.name(spec["tool"]), {
        spec["reply_to"]: reply_to, spec["to"]: to, spec["subject"]: subject, spec["body"]: text}, \
        spec["reply_to"], text


def _mail(paths, cfg, store, adapter, all_tools, item, found, note, new, cancel):
    params = found.server.get("redraft_params") or {}
    refs = item.get("refs") or {}
    thread = refs.get("thread_id") or item["key"].split(":", 1)[1]
    draft = item.get("draft") or {}
    draft_id = "" if new else draft.get("gmail_draft_id") or ""
    needed = [params[name]["tool"] for name in ["read_thread"]
              + (["create"] if draft.get("gmail_draft_id") else [])
              + (["get_draft", "update"] if draft_id else [])]
    missing = [bare for bare in needed if not found.name(bare)]
    if missing:
        return RedraftResult("error", "Cannot write a fresh draft: %s not found. Run `alfred doctor`."
                             % ", ".join(missing))
    read = params["read_thread"]
    calls = {"read": {"tool": found.name(read["tool"]), "input": {read["thread"]: thread}}}
    rules = {found.name(read["tool"]): {"equals": {read["thread"]: thread}}}
    if draft_id:
        get = params["get_draft"]
        args = {get["id"]: draft_id, get["format"]: get["format_value"]}
        calls["draft"] = {"tool": found.name(get["tool"]), "input": args}
        rules[found.name(get["tool"])] = {"equals": args, "allowed_keys": sorted(args), "max_calls": 1}
    result, outcome, problem = _read_session(paths, cfg, adapter, all_tools, item, note, calls, rules, cancel)
    if result is None:
        return RedraftResult("unchanged", problem)
    fetched = None
    if draft_id:
        fetched = fetched_draft(outcome.tool_calls, calls["draft"]["tool"], calls["draft"]["input"])
        if fetched is None:
            return RedraftResult("unchanged", "Nothing changed: Alfred could not read the draft in "
                                              "your mailbox, or it is gone.", offer_new=True)
    try:
        mode, tool, args, required, text = _mail_plan(item, found, result, fetched)
    except ValueError as exc:
        return RedraftResult("unchanged", "Nothing changed: %s." % exc)
    if mode == "list":
        spec = params["create"]
        return _list(store, item, note, text, args[spec["reply_to"]],
                     refs={"message_id": args[spec["reply_to"]]},
                     recipients=args[spec["to"]], subject=args[spec["subject"]])
    call, through, interrupted = _write_session(paths, cfg, adapter, all_tools, tool, args, required)
    try:
        return _settle_mail(store, item, found, mode, args, text, call, through, note)
    finally:
        if isinstance(interrupted, Hangup):
            raise interrupted


def _settle_mail(store, item, found, mode, args, text, call, through, note):
    """Record what the write did. note is the person's note for a fresh draft, or None when the
    draft created is the one they were shown."""
    params = found.server["redraft_params"]
    old_id = (item.get("draft") or {}).get("gmail_draft_id") or ""
    if call is None:
        if through:
            store.event("redraft_unknown", item=item["id"], source=item["source"])
            return RedraftResult("unknown", "A draft may have been written, but Alfred could not "
                                            "confirm it. Check your mailbox; the list is unchanged.")
        return RedraftResult("unchanged", "Nothing changed: the draft was not written.")
    spec = params["update" if mode == "updated" else "create"]
    new_id, url, thread = old_id if mode == "updated" else "", "", ""
    for answer in json_answers(call.result):
        new_id = new_id or answer.get("id") or answer.get("draftId") or ""
        url = url or answer.get("viewUrl") or ""
        thread = thread or answer.get("threadId") or ""
    key = item["key"]
    if mode != "updated" and (not new_id or "%s:%s" % (item["source"], thread) != key):
        if new_id:
            store.event("unshown_draft", draft=new_id, key="%s:%s" % (item["source"], thread))
        store.event("redraft", item=item["id"], source=item["source"], outcome="not_shown")
        return RedraftResult("unknown", "A new draft was written, but Alfred cannot tell that it is "
                                        "on this thread, so the list is unchanged. Check your mailbox.")
    now_iso = iso(now_utc())

    def change(doc):
        target = merge.find(doc, item["id"])
        if target is None:
            return
        target["draft"] = {
            "text": text, "to": item["source"], "based_on": args.get(params["create"]["reply_to"]) or
            (target.get("draft") or {}).get("based_on", ""), "needs_input": has_open_question(text),
            "gmail_draft_id": str(new_id)[:200], "recipients": list(args[spec["to"]]),
            "subject": args[spec["subject"]], "url": str(url or (target.get("draft") or {}).get("url") or "")[:1000],
            "edited": False}
        if note is not None:
            target["research"] = merge.without_warnings(target.get("research"))
            target["redraft"] = {"at": now_iso, "note": note}
        target["updated_at"] = now_iso
    store.update_items(change)
    if mode == "beside" and old_id:
        store.event("unshown_draft", draft=old_id, key=key)
    store.event("redraft", item=item["id"], source=item["source"], outcome=mode)
    where = sources_mod.title(item["source"])
    if mode == "updated":
        return RedraftResult("updated", "Updated your draft in %s with a fresh one." % where)
    if mode == "beside":
        return RedraftResult("beside", "Left your draft alone: it changed since Alfred wrote it, or "
                                       "Alfred could not tell. A new draft is beside it in %s." % where)
    return RedraftResult("new", "Wrote a new draft in %s." % where)


def _list(store, item, note, text, based_on, refs=(), **fields):
    """Put the new reply in the list, for the person's choice, and write nothing anywhere else.
    refs: what the new reply changes in the item's refs; fields: the draft's other fields."""
    now_iso = iso(now_utc())

    def change(doc):
        target = merge.find(doc, item["id"])
        if target is None or merge.maybe_sent(target) or target.get("status") not in merge.OPEN:
            return False
        target["draft"] = dict({
            "text": text, "to": item["source"],
            "based_on": based_on or str((target.get("draft") or {}).get("based_on") or "")[:120],
            "needs_input": has_open_question(text), "gmail_draft_id": "", "recipients": [],
            "url": "", "edited": False}, **fields)
        target["refs"] = dict(target.get("refs") or {}, **dict(refs))
        target["research"] = merge.without_warnings(target.get("research"))
        target["redraft"] = {"at": now_iso, "note": note}
        merge.set_status(doc, item["id"], merge.open_status(target), now_iso)
        return True
    if not store.update_items(change):
        return RedraftResult("unchanged", "Nothing changed: the item closed or a send started meanwhile.")
    store.event("redraft", item=item["id"], source=item["source"], outcome="list")
    return RedraftResult("list", "A fresh reply is in the list, waiting for your choice. Nothing "
                                 "was written in %s." % sources_mod.title(item["source"]), text=text)


def _chat(paths, cfg, store, adapter, all_tools, item, found, note, cancel):
    params = found.server.get("redraft_params") or {}
    refs = item.get("refs") or {}
    channel, thread = refs.get("channel_id") or "", refs.get("thread_ts") or ""
    if not channel:
        return RedraftResult("error", "This item does not say which conversation it is in.")
    spec = params.get("read_thread") if thread else params.get("read_conversation")
    if not spec or not found.name(spec["tool"]):
        return RedraftResult("error", "Cannot write a fresh draft: the read tool was not found. "
                                      "Run `alfred doctor`.")
    args = {spec["to"]: channel}
    if thread:
        args[spec["thread"]] = thread
    tool = found.name(spec["tool"])
    result, outcome, problem = _read_session(paths, cfg, adapter, all_tools, item, note,
                                             {"read": {"tool": tool, "input": args}},
                                             {tool: {"equals": args}}, cancel)
    if result is None:
        return RedraftResult("unchanged", problem)
    return _list(store, item, note, draft_text(result["text"]), str(result.get("based_on") or "")[:120])


def _resolved(paths, cfg, item):
    """(found, all tools, problem): the item's source as the cached tool list resolves it."""
    source = sources_mod.load_all(REPO_DIR).get(item["source"])
    if source is None:
        return None, [], "Alfred has no source %r" % item["source"]
    all_tools = (read_json(paths.tools_cache, None) or {}).get("tools") or []
    found, problems = sources_mod.resolve(source, all_tools, harness_mod.get(cfg.harness),
                                          cfg.sources[item["source"]].tools
                                          if item["source"] in cfg.sources else {})
    return found, all_tools, "; ".join(problems)


def shown_mail(item):
    """What the person approves when they create a mail draft: where it goes, the message it
    answers, the subject and the exact text."""
    draft = item.get("draft") or {}
    return (list(draft.get("recipients") or []), (item.get("refs") or {}).get("message_id") or "",
            draft.get("subject") or "", draft.get("text") or "")


def create(paths, cfg, shown, cancel=None) -> RedraftResult:
    """Create the mail draft of `shown`, the item exactly as the person saw it when they chose
    "Create the draft for you", in the mailbox of the source the item came from. On success the
    item is done: the draft waits in the mailbox for them to send."""
    store = Store(paths)
    item = merge.find(store.load_items(), shown["id"])
    if item is None:
        return RedraftResult("error", "No item %s." % shown["id"])
    draft = item.get("draft") or {}
    where = sources_mod.title(item["source"])
    if item.get("status") not in merge.OPEN or not merge.in_mailbox(draft) or not draft.get("text"):
        return RedraftResult("error", "This item has no mail reply to create.")
    if draft.get("gmail_draft_id"):
        return RedraftResult("error", "The draft is already in %s." % where)
    if shown_mail(item) != shown_mail(shown):
        return RedraftResult("changed", "Not created: the draft changed since it was shown.")
    recipients, reply_to, subject, text = shown_mail(item)
    recipients, subject = [clean(r) for r in recipients], clean(subject)
    if has_open_question(text):
        return RedraftResult("error", "The draft still has a question for you. Change it first.")
    if not reply_to or not recipients or not all(EMAIL.fullmatch(r) for r in recipients):
        return RedraftResult("error", "Not created: Alfred does not know whom the reply goes to or "
                                      "which message it answers. Change the message to fix it.")
    found, all_tools, problem = _resolved(paths, cfg, item)
    spec = ((found.server.get("redraft_params") or {}).get("create") if found else None)
    if not spec or not found.name(spec["tool"]):
        return RedraftResult("error", "Cannot create the draft: %s. Run `alfred doctor`." % (
            problem or "the create tool was not found"))
    args = {spec["reply_to"]: reply_to, spec["to"]: recipients, spec["subject"]: subject,
            spec["body"]: text}
    try:
        lock = DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300).acquire()
    except Busy:
        return RedraftResult("error", "A check is running; try again when it finishes.")
    with lock:
        try:
            call, through, interrupted = _write_session(
                paths, cfg, harness_mod.get(cfg.harness), all_tools, found.name(spec["tool"]), args,
                spec["reply_to"], cancel)
            result = _settle_mail(store, item, found, "new", args, text, call, through, None)
        finally:
            prune_runs(paths)
    if result.outcome == "new":
        now_iso = iso(now_utc())
        store.update_items(lambda doc: merge.set_status(doc, item["id"], "done", now_iso,
                                                        reason="draft created"))
        store.event("draft_created", item=item["id"], source=item["source"])
        result = RedraftResult("new", "Saved in %s, in the thread. It's off the list." % where)
    if isinstance(interrupted, Hangup):
        raise interrupted
    return result


def redraft(paths, cfg, ref, note="", new=False, cancel=None) -> RedraftResult:
    """Write a fresh draft of item ref's reply, as the person asked. new: for mail, write a new
    draft beside the one the item has, without reading it."""
    store = Store(paths)
    item = merge.find(store.load_items(), ref)
    if item is None:
        return RedraftResult("error", "No item %s." % ref)
    if item.get("status") not in merge.OPEN:
        return RedraftResult("error", "%s is closed." % item["id"])
    if merge.maybe_sent(item):
        return RedraftResult("error", "This reply may have been sent. Check the conversation first.")
    delivery = sources_mod.delivery(item.get("source"))
    if delivery not in (sources_mod.SENDS, sources_mod.MAILBOX):
        return RedraftResult("error", "Alfred cannot write a fresh draft for %s yet." % item.get("source"))
    adapter = harness_mod.get(cfg.harness)
    found, all_tools, problem = _resolved(paths, cfg, item)
    if found is None:
        return RedraftResult("error", "Cannot write a fresh draft: %s. Run `alfred doctor`." % problem)
    note = draft_text(note)[:1000]
    try:
        lock = DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300).acquire()
    except Busy:
        return RedraftResult("error", "A check is running; try again when it finishes.")
    with lock:
        try:
            if delivery == sources_mod.SENDS:
                return _chat(paths, cfg, store, adapter, all_tools, item, found, note, cancel)
            return _mail(paths, cfg, store, adapter, all_tools, item, found, note, new, cancel)
        except KeyboardInterrupt as exc:
            if isinstance(exc, Hangup):
                raise
            return RedraftResult("unchanged", "Stopped. Nothing changed.")
        finally:
            prune_runs(paths)
