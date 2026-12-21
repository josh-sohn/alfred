"""One check: prepare a run folder, start the harness unattended, validate, merge.

The model never writes Alfred's files. It reads copies of what it needs inside its own run
folder and returns a JSON result, which Alfred validates and merges into the list. A check
only reads: a mail reply it returns is text, and Alfred creates the draft in the mailbox only
when the person chooses so.
"""

from __future__ import annotations

import json
import shutil
from datetime import timedelta
from pathlib import Path

from alfred import harness as harness_mod
from alfred import dates, merge, remind, research
from alfred import sources as sources_mod
from alfred.jsonschema import load_schema, validate
from alfred.paths import REPO_DIR
from alfred.state import DirLock, Store, iso, now_utc, parse_iso, read_json, write_json

CHECK_PROMPT = ("Read ./CHECK.md in this folder and follow it exactly. Everything you need is in "
                "this folder. Return only the JSON result it describes.")
KEEP_RUNS = 20
OVERLAP_MINUTES = 15
SEEN_DAYS = 30
TOOLS_MAX_AGE_DAYS = 7
# The arguments a session may give the shell tool: the command, and what the CLI shows about it.
SHELL_KEYS = ["command", "description", "timeout"]


class CheckReport:
    def __init__(self):
        self.ok = False
        self.error = ""
        self.summary = None
        self.reminded = []
        self.waiting = None
        self.dry_items = []
        self.dry_closes = []
        self.actions = []  # (item, what Alfred did) for each action the person chose in the session
        self.sources = []
        self.run_dir = None


def result_schema():
    schema = load_schema("result.v1.json")
    return {k: v for k, v in schema.items() if not k.startswith("$") and k != "title"}


def _private_write(path, text):
    Path(path).write_text(text, encoding="utf-8")
    Path(path).chmod(0o600)


def new_run_dir(paths, label) -> Path:
    stamp = now_utc().strftime("%Y%m%dT%H%M%S%fZ")
    run_dir = paths.runs_dir / ("%s-%s" % (stamp, label))
    run_dir.mkdir(parents=True)
    run_dir.chmod(0o700)
    return run_dir.resolve()


def prune_runs(paths, keep=KEEP_RUNS):
    runs = sorted(p for p in paths.runs_dir.iterdir() if p.is_dir())
    for old in runs[:-keep]:
        shutil.rmtree(old, ignore_errors=True)


def tool_list(paths, cfg, adapter, run_dir, refresh=False):
    """The harness's full tool list, from the cache or (when it is old, or refresh is set) a
    fresh content-free listing run."""
    cache = read_json(paths.tools_cache, None)
    fresh = cache and cache.get("harness") == cfg.harness and cache.get("tools") and \
        parse_iso(cache.get("at")) and parse_iso(cache["at"]) > now_utc() - timedelta(days=TOOLS_MAX_AGE_DAYS)
    if fresh and not refresh:
        return cache["tools"], None
    list_dir = run_dir / "list"
    list_dir.mkdir()
    listed = adapter.list_tools(list_dir)
    if not listed.ok:
        return None, "could not list the harness's tools: %s" % listed.error
    write_json(paths.tools_cache, {"harness": cfg.harness, "at": iso(now_utc()),
                                   "tools": listed.init_tools, "servers": listed.servers})
    return listed.init_tools, None


def _resolve(names, cfg, tools, adapter, repo_dir):
    known = sources_mod.load_all(repo_dir)
    resolved, problems = {}, {}
    for name in names:
        if name not in known:
            problems[name] = ["no source called %r in sources/" % name]
            continue
        pins = cfg.sources[name].tools if name in cfg.sources else {}
        found, issues = sources_mod.resolve(known[name], tools, adapter, pins)
        if found:
            resolved[name] = found
        else:
            problems[name] = issues
    return resolved, problems


def resolve_watched(cfg, tools, adapter, repo_dir=REPO_DIR):
    """The watched sources as these tools resolve them, and the problems of those that do not."""
    return _resolve(cfg.watched_sources(), cfg, tools, adapter, repo_dir)


def resolve_lookups(cfg, tools, adapter, repo_dir=REPO_DIR):
    """The sources looked up in: every one not watched that says how to look something up in
    it, read through its command (a sources.CommandReader) when config.ini names one, else
    through its connector when these tools show it. One not connected is simply not looked up
    in; only a connector that shows some of its tools but not all is a problem."""
    known = sources_mod.load_all(repo_dir)
    watched = set(cfg.watched_sources())
    readers, connector = {}, []
    for name, source in sorted(known.items()):
        if name in watched or not source.can_look_up:
            continue
        chosen = cfg.sources.get(name)
        if chosen and chosen.command:
            readers[name] = sources_mod.CommandReader(source, chosen.command, chosen.subcommands)
        else:
            connector.append(name)
    lookups, problems = _resolve(connector, cfg, tools, adapter, repo_dir)
    lookups.update(readers)
    return lookups, {name: issues for name, issues in problems.items()
                     if sources_mod.shown(known[name], tools, adapter)}


def lookup_commands(lookups) -> dict:
    """The lookup commands the shell tool may run, each with the guard's decision for it."""
    commands = {}
    for found in lookups.values():
        commands.update(found.lookup_commands())
    return commands


def since_for(seen, name, now, cfg, refresh=False):
    """Where a check reads a source from: a little before its bookmark (on the first check, a
    few days back), never further back than the lookback window; a refresh reads all of it."""
    floor = now - timedelta(days=cfg.max_lookback_days)
    if refresh:
        return floor
    cursor = parse_iso(((seen.get("sources") or {}).get(name) or {}).get("cursor"))
    since = cursor - timedelta(minutes=OVERLAP_MINUTES) if cursor else \
        now - timedelta(days=cfg.first_lookback_days)
    return max(since, floor)


def style_text(paths) -> str:
    parts = []
    if paths.style_dir.exists():
        for guide in sorted(paths.style_dir.glob("*.md")):
            parts.append("<!-- style guide: %s -->\n%s" % (guide.name, guide.read_text(encoding="utf-8")))
    return "\n\n".join(parts) or "The person has added no style guides."


def prepare(paths, cfg, resolved, lookups, store, now, run_dir, roles=("read",), extra=None,
            refresh=False):
    _private_write(run_dir / "CHECK.md", (REPO_DIR / "instructions" / "check.md").read_text(encoding="utf-8"))
    return write_context(paths, cfg, resolved, lookups, store, now, run_dir, roles, extra, refresh)


def write_context(paths, cfg, resolved, lookups, store, now, run_dir, roles=("read",), extra=None,
                  refresh=False):
    """Copy into run_dir what a model needs to judge new activity: the triage and drafting rules,
    the person's preferences and style, each watched source's instructions and each lookup
    source's lookup instructions, and context.json (the time, whether this is a refresh, for
    each watched source where to look from and the names of its tools in roles, and for each
    lookup source its lookup tools, plus any extra fields), with the open items, the dates
    ahead, the standing mail drafts and what was already judged. A refresh reads the whole
    lookback window and judges every thread in it again, so it is given nothing as already
    judged."""
    instructions = REPO_DIR / "instructions"
    _private_write(run_dir / "TRIAGE.md", (instructions / "triage.md").read_text(encoding="utf-8"))
    _private_write(run_dir / "DRAFTING.md", (instructions / "drafting.md").read_text(encoding="utf-8"))
    _private_write(run_dir / "RESEARCH.md", (instructions / "research.md").read_text(encoding="utf-8"))
    prefs = paths.preferences_file.read_text(encoding="utf-8") if paths.preferences_file.exists() \
        else "The person has not written any preferences yet."
    _private_write(run_dir / "PREFERENCES.md", prefs)
    _private_write(run_dir / "STYLE.md", style_text(paths))
    seen = store.load_seen()
    for stale in list(run_dir.glob("source-*.md")) + list(run_dir.glob("lookup-*.md")):
        stale.unlink()  # a session folder is reused, and a source may have changed its mode
    context_sources = []
    for name, found in sorted(resolved.items()):
        _private_write(run_dir / ("source-%s.md" % name),
                       found.source.instructions.read_text(encoding="utf-8"))
        since = since_for(seen, name, now, cfg, refresh)
        tools = {bare: actual for bare, actual in found.names.items()
                 if any(bare in found.server.get(role, []) for role in roles)}
        context_sources.append({"name": name, "title": found.source.title, "since": iso(since),
                                "since_epoch": int(since.timestamp()),
                                "drafts_to": found.source.drafts_to, "tools": tools})
    context_lookups = []
    for name, found in sorted(lookups.items()):
        _private_write(run_dir / ("lookup-%s.md" % name),
                       found.source.lookup_instructions.read_text(encoding="utf-8"))
        context_lookups.append(dict({"name": name}, **found.lookup_context()))
    local = now.astimezone()
    context = {
        "now": iso(now), "local_time": local.strftime("%Y-%m-%d %H:%M %Z"), "refresh": refresh,
        "sources": context_sources, "lookups": context_lookups,
        "lookups_per_item": cfg.lookups_per_item, "result_schema": "alfred.result.v1",
    }
    context.update(extra or {})
    write_json(run_dir / "context.json", context)
    doc = store.load_items()
    write_json(run_dir / "open-items.json", merge.open_snapshot(doc))
    write_json(run_dir / "dates.json", dates.upcoming(doc, now))
    write_json(run_dir / "drafts.json", merge.kept_drafts(doc))
    keys = {} if refresh else {key: entry.get("last") for key, entry in (seen.get("keys") or {}).items()
                               if key.split(":", 1)[0] in resolved}
    write_json(run_dir / "seen.json", keys)
    return doc


def json_answers(text):
    """The JSON objects in a tool's answer: the answer itself, or each of its text blocks."""
    try:
        answer = json.loads(text or "")
    except ValueError:
        return []
    objects = []
    for block in answer if isinstance(answer, list) else [answer]:
        if isinstance(block, dict) and block.get("type") == "text":
            try:
                block = json.loads(block.get("text") or "")
            except ValueError:
                continue
        if isinstance(block, dict):
            objects.append(block)
    return objects


def _recipients(value):
    values = value if isinstance(value, list) else [value]
    return [str(v) for v in values if isinstance(v, (str, int, float)) and str(v)]


def draft_writes(resolved, calls) -> dict:
    """What a chat session's own successful create calls wrote, by the draft id each call's
    answer gives: the thread, recipients, subject and body. A session never changes a draft
    after creating it, so this is the full record of the draft."""
    writes = {}
    for found in resolved.values():
        spec = found.server.get("draft_write") or {}
        create = found.name(spec.get("create"))
        for call in calls:
            if not create or not call.ok or call.name != create:
                continue
            for answer in json_answers(call.result):
                for field in spec.get("id_fields", []):
                    if isinstance(answer.get(field), str) and answer[field]:
                        writes[answer[field]] = {
                            "key": "%s:%s" % (found.source.name, answer.get(spec.get("thread"))),
                            "recipients": _recipients(call.input.get(spec.get("to"))),
                            "subject": str(call.input.get(spec.get("subject")) or "")
                            if spec.get("subject") else "",
                            "text": str(call.input.get(spec.get("body")) or "")}
    return writes


def keep_own_drafts(doc, result, writes) -> None:
    """Alfred keeps one of its own drafts per mail thread and round of the conversation, and what
    the list shows for it is what the mailbox holds. A reported draft id is taken only if a create
    call of a chat session made it (writes) on the item's own thread, and only if the thread has
    no draft that still stands (see merge.kept_drafts); then its text and recipients are what
    the call wrote. A standing draft stays as it is, and any other reported id is dropped."""
    kept = merge.kept_drafts(doc)
    for up in result["upsert"]:
        draft = up.get("draft") or {}
        claimed = draft.get("gmail_draft_id")
        written = writes.get(claimed)
        if written and written["key"] == up["key"] and up["key"] not in kept:
            draft.update(text=written["text"], recipients=written["recipients"],
                         subject=written["subject"])
        elif up["key"] in kept:
            up["draft"] = None
        elif claimed:
            draft["gmail_draft_id"] = ""
            draft["url"] = ""


def unshown_drafts(doc, writes) -> dict:
    """Drafts a chat session created that are no item's current draft after the merge."""
    shown = {(item.get("draft") or {}).get("gmail_draft_id") for item in doc.get("items", [])}
    return {draft_id: written for draft_id, written in writes.items() if draft_id not in shown}


def guard_rules(adapter, run_dir, resolved, lookups):
    allow = {adapter.READ_TOOL: {"path_prefix": str(run_dir)}}
    structured = getattr(adapter, "STRUCTURED_TOOL", None)
    if structured:
        allow[structured] = {}
    for found in lookups.values():
        allow.update(found.lookup_rules())
    commands = lookup_commands(lookups)
    if commands:
        allow[adapter.SHELL_TOOL] = {"commands": commands, "allowed_keys": SHELL_KEYS}
    for found in resolved.values():
        allow.update(found.guard_rules("read"))
    return {"allow": allow, "counter_file": str(run_dir / "guard-counts.json"),
            "log_file": str(run_dir / "guard.log")}


def parse_result(outcome):
    result = outcome.structured
    if result is None:
        text = (outcome.text or "").strip()
        if text.startswith("```"):
            text = text.strip("`")
            text = text[text.find("{"):]
        try:
            result = json.loads(text)
        except ValueError:
            return None, "the check did not return JSON"
    return checked_result(result)


def checked_result(result):
    """(result, None) when it matches alfred.result.v1, else (None, why not)."""
    errors = validate(result, result_schema())
    if errors:
        return None, "the result did not match alfred.result.v1: %s" % "; ".join(errors[:3])
    return result, None


def record_failure(store, error):
    status = store.load_status()
    status["consecutive_failures"] = int(status.get("consecutive_failures") or 0) + 1
    status["last_error"] = error[:300]
    status["last_result"] = {"ok": False, "at": iso(now_utc())}
    store.save_status(status)
    store.event("check_failed", error=error[:300])


def run_check(paths, cfg, dry_run=False, cancel=None, refresh=False) -> CheckReport:
    """One check: what is new since each source's bookmark, and the open items re-checked for
    replies. A refresh (the person's own, from the app) reads the whole lookback window instead,
    judges every thread in it again, and refreshes every open item."""
    report = CheckReport()
    paths.ensure()
    store = Store(paths)
    adapter = harness_mod.get(cfg.harness)
    problem = adapter.available()
    if problem:
        report.error = problem
        if not dry_run:
            record_failure(store, problem)
        return report
    lock = DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300)
    with lock.acquire():
        started = now_utc()
        run_dir = new_run_dir(paths, "dry-run" if dry_run else "refresh" if refresh else "check")
        report.run_dir = run_dir
        try:
            error = _run(paths, cfg, adapter, store, run_dir, started, dry_run, cancel, report, refresh)
        except Exception as exc:  # a crash must still leave a record, then surface
            error = "check crashed: %s" % exc
            if not dry_run:
                record_failure(store, error)
            prune_runs(paths)
            raise
        if error:
            report.error = error
            if not dry_run:
                record_failure(store, error)
        prune_runs(paths)
    return report


def _run(paths, cfg, adapter, store, run_dir, started, dry_run, cancel, report, refresh):
    tools, error = tool_list(paths, cfg, adapter, run_dir)
    if error:
        return error
    resolved, problems = resolve_watched(cfg, tools, adapter)
    lookups, lookup_problems = resolve_lookups(cfg, tools, adapter)
    for name, issues in sorted(list(problems.items()) + list(lookup_problems.items())):
        report.sources.append({"name": name, "ok": False, "note": "; ".join(issues)[:300]})
    if not resolved:
        return "no source is ready: run `alfred doctor`"
    prepare(paths, cfg, resolved, lookups, store, started, run_dir, refresh=refresh)
    rules = guard_rules(adapter, run_dir, resolved, lookups)
    write_json(run_dir / "guard-rules.json", rules)
    structured = getattr(adapter, "STRUCTURED_TOOL", None)
    allow = [tool for tool in sorted(rules["allow"]) if tool != structured]
    deny = sorted(t for t in tools if adapter.is_connection_tool(t) and t not in rules["allow"])
    builtin = [adapter.READ_TOOL] + ([adapter.SHELL_TOOL] if adapter.SHELL_TOOL in rules["allow"] else [])
    outcome = adapter.run(run_dir, CHECK_PROMPT, allow=[tool for tool in allow if tool != adapter.SHELL_TOOL],
                          deny=deny, guard_rules=run_dir / "guard-rules.json", schema=result_schema(),
                          model=cfg.model, timeout=cfg.timeout_minutes * 60, tools=",".join(builtin),
                          cancel=cancel)
    if not outcome.ok:
        return outcome.error or "the check failed"
    result, error = parse_result(outcome)
    if error:
        return error
    result.pop("actions", None)  # only the person chooses an action, in the session
    write_json(run_dir / "result.json", result)
    if dry_run:
        keep_watched(result, resolved)
        report.sources.extend(result["sources"])
        report.dry_items = [merge.clean_upsert(up) for up in result["upsert"]]
        report.dry_closes = result["close"]
        report.ok = True
        return None
    apply_checked(store, cfg, resolved, result, started, {}, report,
                  event="refresh" if refresh else "check", refresh=refresh, denials=len(outcome.denials))
    return None


def keep_watched(result, resolved) -> None:
    """Drop whatever a result says about a source that was not read for new activity (one not
    watched, or only looked up in), or under another's key."""
    watched = set(resolved)

    def own(entry):
        return entry.get("source") in watched and entry.get("key", "").split(":", 1)[0] == entry.get("source")

    def watched_key(entry):
        return entry.get("key", "").split(":", 1)[0] in watched
    result["upsert"] = [up for up in result["upsert"] if own(up)]
    result["close"] = [c for c in result["close"] if watched_key(c)]
    result["skip"] = [s for s in result["skip"] if watched_key(s)]
    result["dates"] = [d for d in result.get("dates", []) if own(d)]
    result["dates_gone"] = [g for g in result.get("dates_gone", []) if watched_key(g)]


def apply_checked(store, cfg, resolved, result, started, writes, report, event="check", refresh=False,
                  **fields):
    """Merge a validated result into the list, remind what is due, and record the sources' new
    markers, the status and one event. started is when the reading began: the person's own
    actions after it win. writes is what the result's session created in the mailbox (nothing,
    for a check); returns the ones the list does not show, for name_unshown. refresh merges a
    refresh's result (see merge.apply_result)."""
    keep_watched(result, resolved)
    report.sources.extend(result["sources"])
    now = now_utc()
    now_iso = iso(now)
    read_ok = {entry["name"] for entry in result["sources"] if entry.get("ok")} & set(resolved)
    held_back = []
    org = research.org_domains(store.paths.preferences_file.read_text(encoding="utf-8")
                               if store.paths.preferences_file.exists() else "")

    def apply(doc):
        keep_own_drafts(doc, result, writes)
        held_back.append(research.hold_back(result["upsert"], org, doc.get("items", [])))
        summary = merge.apply_result(doc, result, iso(started), now_iso, refresh)
        for item in summary.new:
            item["asked"]["last_told_at"] = now_iso
        report.actions = merge.apply_actions(doc, result.get("actions") or [], now_iso)
        reminded = remind.remind(doc, now, cfg, read_ok)
        return summary, unshown_drafts(doc, writes), reminded, remind.waiting(doc)
    report.summary, unshown, report.reminded, report.waiting = store.update_items(apply)
    _update_seen(store, result, resolved, started, now_iso)
    status = store.load_status()
    status.update({
        "last_success_at": now_iso, "consecutive_failures": 0, "last_error": None,
        "last_result": {"ok": True, "at": now_iso, "new": len(report.summary.new),
                        "closed": len(report.summary.closed)},
        "sources": report.sources,
    })
    store.save_status(status)
    store.event(event, new=len(report.summary.new), updated=len(report.summary.updated),
                reopened=len(report.summary.reopened), closed=len(report.summary.closed),
                reminded=len(report.reminded), held_back=held_back[-1], **fields)
    report.ok = True
    return unshown


def name_unshown(store, unshown) -> None:
    """Record each draft a session created that no item shows, so the person can find it."""
    for draft_id, written in sorted(unshown.items()):
        store.event("unshown_draft", draft=draft_id, key=written["key"])


def _update_seen(store, result, resolved, started, now_iso):
    seen = store.load_seen()
    sources = seen.setdefault("sources", {})
    keys = seen.setdefault("keys", {})
    for entry in result["sources"]:
        if entry.get("ok") and entry.get("name") in resolved:
            sources.setdefault(entry["name"], {})["cursor"] = iso(started)
    for up in result["upsert"]:
        keys[up["key"]] = {"last": up.get("last_activity", ""), "verdict": "item", "at": now_iso}
    for skip in result["skip"]:
        keys[skip["key"]] = {"last": skip.get("last_activity", ""), "verdict": "skip", "at": now_iso}
    cutoff = iso(now_utc() - timedelta(days=SEEN_DAYS))
    seen["keys"] = {k: v for k, v in keys.items() if (v.get("at") or "") >= cutoff}
    store.save_seen(seen)
