"""One check: prepare a run folder, start the harness unattended, validate, merge.

The model never writes Alfred's files. It reads copies of what it needs inside its own run
folder and returns a JSON result, which Alfred validates and merges into the list.
"""

from __future__ import annotations

import json
import re
import shutil
from datetime import timedelta
from pathlib import Path

from alfred import harness as harness_mod
from alfred import merge, schedule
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
GONE = re.compile(r"\b(404|not[ _]found)\b", re.IGNORECASE)


class CheckReport:
    def __init__(self):
        self.ok = False
        self.error = ""
        self.summary = None
        self.dry_items = []
        self.dry_closes = []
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


def tool_list(paths, cfg, adapter, run_dir):
    """The harness's full tool list, from the cache or a fresh content-free listing run."""
    cache = read_json(paths.tools_cache, None)
    fresh = cache and cache.get("harness") == cfg.harness and cache.get("tools") and \
        parse_iso(cache.get("at")) and parse_iso(cache["at"]) > now_utc() - timedelta(days=TOOLS_MAX_AGE_DAYS)
    if fresh:
        return cache["tools"], None
    list_dir = run_dir / "list"
    list_dir.mkdir()
    listed = adapter.list_tools(list_dir)
    if not listed.ok:
        return None, "could not list the harness's tools: %s" % listed.error
    write_json(paths.tools_cache, {"harness": cfg.harness, "at": iso(now_utc()),
                                   "tools": listed.init_tools, "servers": listed.servers})
    return listed.init_tools, None


def resolve_enabled(cfg, tools, adapter, repo_dir=REPO_DIR):
    known = sources_mod.load_all(repo_dir)
    resolved, problems = {}, {}
    for name in cfg.enabled_sources():
        if name not in known:
            problems[name] = ["no source called %r in sources/" % name]
            continue
        found, issues = sources_mod.resolve(known[name], tools, adapter, cfg.sources[name].tools)
        if found:
            resolved[name] = found
        else:
            problems[name] = issues
    return resolved, problems


def since_for(seen, name, now, cfg):
    floor = now - timedelta(days=cfg.max_lookback_days)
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


def prepare(paths, cfg, resolved, store, now, dry_run, run_dir):
    instructions = REPO_DIR / "instructions"
    _private_write(run_dir / "CHECK.md", (instructions / "check.md").read_text(encoding="utf-8"))
    _private_write(run_dir / "TRIAGE.md", (instructions / "triage.md").read_text(encoding="utf-8"))
    _private_write(run_dir / "DRAFTING.md", (instructions / "drafting.md").read_text(encoding="utf-8"))
    prefs = paths.preferences_file.read_text(encoding="utf-8") if paths.preferences_file.exists() \
        else "The person has not written any preferences yet."
    _private_write(run_dir / "PREFERENCES.md", prefs)
    _private_write(run_dir / "STYLE.md", style_text(paths))
    seen = store.load_seen()
    context_sources = []
    for name, found in sorted(resolved.items()):
        _private_write(run_dir / ("source-%s.md" % name),
                       found.source.instructions.read_text(encoding="utf-8"))
        since = since_for(seen, name, now, cfg)
        tools = {bare: actual for bare, actual in found.names.items()
                 if bare in found.server.get("read", []) or
                 (not dry_run and bare in found.server.get("draft", []))}
        context_sources.append({"name": name, "since": iso(since),
                                "since_epoch": int(since.timestamp()),
                                "drafts_to": found.source.drafts_to, "tools": tools})
    local = now.astimezone()
    write_json(run_dir / "context.json", {
        "now": iso(now), "local_time": local.strftime("%Y-%m-%d %H:%M %Z"),
        "dry_run": dry_run, "sources": context_sources, "result_schema": "alfred.result.v1",
    })
    doc = store.load_items()
    write_json(run_dir / "open-items.json", merge.open_snapshot(doc))
    write_json(run_dir / "drafts.json", merge.recorded_drafts(doc))
    keys = {key: entry.get("last") for key, entry in (seen.get("keys") or {}).items()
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
    """What this check's own successful create calls wrote, by the draft id each call's answer
    gives: the thread, recipients and body. Alfred never changes a draft after creating it, so
    this is the full record of the draft."""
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
                            "thread": answer.get(spec.get("thread")),
                            "recipients": _recipients(call.input.get(spec.get("to"))),
                            "text": str(call.input.get(spec.get("body")) or "")}
    return writes


def draft_reads(resolved, calls) -> dict:
    """What this check's own reads of recorded drafts found, by draft id: "exists", "gone" (the
    service said not found: sent or deleted) or "failed" (anything else)."""
    reads = {}
    for found in resolved.values():
        spec = found.server.get("draft_write") or {}
        read = found.name(spec.get("read"))
        for call in calls:
            if read and call.name == read:
                state = "exists" if call.ok else "gone" if GONE.search(call.result or "") else "failed"
                reads[call.input.get(spec.get("read_id"))] = state
    return reads


def keep_own_drafts(doc, result, writes, reads) -> None:
    """Alfred keeps at most one of its own drafts per mail thread, and what the list shows for it
    is what the mailbox holds. A reported draft is taken only if a create call of this check made
    it on the item's own thread, and only if the thread had no recorded Alfred draft or a read in
    this check found that draft gone; then its text and recipients are what the call wrote.
    Otherwise a recorded draft stays as it is, marked when it could not be read, and any other
    reported id is dropped."""
    items = {item["key"]: item for item in doc.get("items", [])}
    for up in result["upsert"]:
        item = items.get(up["key"]) or {}
        recorded = (item.get("draft") or {}).get("gmail_draft_id")
        if recorded and reads.get(recorded) in ("exists", "failed"):
            item["draft"]["unchecked"] = reads[recorded] == "failed"
        draft = up.get("draft") or {}
        written = writes.get(draft.get("gmail_draft_id"))
        thread = up["key"].split(":", 1)[-1]
        if written and written["thread"] == thread and (not recorded or reads.get(recorded) == "gone"):
            draft.update(text=written["text"], recipients=written["recipients"])
        elif recorded:
            up["draft"] = None
        elif draft.get("gmail_draft_id"):
            draft["gmail_draft_id"] = ""
            draft["url"] = ""


def guard_rules(adapter, run_dir, resolved, dry_run, doc):
    allow = {adapter.READ_TOOL: {"path_prefix": str(run_dir)}}
    structured = getattr(adapter, "STRUCTURED_TOOL", None)
    if structured:
        allow[structured] = {}
    for found in resolved.values():
        allow.update(found.guard_rules("read"))
        if not dry_run:
            allow.update(found.guard_rules("draft"))
    ids = sorted(merge.recorded_drafts(doc).values())
    for rule in allow.values():
        for field, choices in list((rule.get("one_of") or {}).items()):
            if choices == "$alfred_draft_ids":
                rule["one_of"][field] = ids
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
    errors = validate(result, result_schema())
    if errors:
        return None, "the result did not match alfred.result.v1: %s" % "; ".join(errors[:3])
    return result, None


def record_failure(store, error):
    status = store.load_status()
    status["consecutive_failures"] = int(status.get("consecutive_failures") or 0) + 1
    status["last_error"] = error[:300]
    status["last_result"] = {"ok": False, "at": iso(now_utc())}
    status["retry_at"] = iso(schedule.retry_time(now_utc())) if status["consecutive_failures"] == 1 else None
    store.save_status(status)
    store.event("check_failed", error=error[:300])


def run_check(paths, cfg, dry_run=False, cancel=None) -> CheckReport:
    report = CheckReport()
    paths.ensure()
    store = Store(paths)
    adapter = harness_mod.get(cfg.harness)
    problem = adapter.available()
    if problem:
        report.error = problem
        if not dry_run:
            status = store.load_status()
            status["last_attempt_at"] = iso(now_utc())
            store.save_status(status)
            record_failure(store, problem)
        return report
    lock = DirLock(paths.check_lock, stale_after=cfg.timeout_minutes * 60 + 300)
    with lock.acquire():
        started = now_utc()
        started_iso = iso(started)
        if not dry_run:
            status = store.load_status()
            status["last_attempt_at"] = started_iso
            status["retry_at"] = None
            store.save_status(status)
        run_dir = new_run_dir(paths, "dry-run" if dry_run else "check")
        report.run_dir = run_dir
        try:
            error = _run(paths, cfg, adapter, store, run_dir, started, dry_run, cancel, report)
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


def _run(paths, cfg, adapter, store, run_dir, started, dry_run, cancel, report):
    tools, error = tool_list(paths, cfg, adapter, run_dir)
    if error:
        return error
    resolved, problems = resolve_enabled(cfg, tools, adapter)
    for name, issues in problems.items():
        report.sources.append({"name": name, "ok": False, "note": "; ".join(issues)[:300]})
    if not resolved:
        return "no source is ready: run `alfred doctor`"
    doc = prepare(paths, cfg, resolved, store, started, dry_run, run_dir)
    rules = guard_rules(adapter, run_dir, resolved, dry_run, doc)
    write_json(run_dir / "guard-rules.json", rules)
    structured = getattr(adapter, "STRUCTURED_TOOL", None)
    allow = [tool for tool in sorted(rules["allow"]) if tool != structured]
    deny = sorted(t for t in tools if adapter.is_connection_tool(t) and t not in rules["allow"])
    outcome = adapter.run(run_dir, CHECK_PROMPT, allow=allow, deny=deny,
                          guard_rules=run_dir / "guard-rules.json", schema=result_schema(),
                          model=cfg.model, timeout=cfg.timeout_minutes * 60, cancel=cancel)
    if not outcome.ok:
        return outcome.error or "the check failed"
    result, error = parse_result(outcome)
    if error:
        return error
    write_json(run_dir / "result.json", result)
    enabled = set(resolved)
    result["upsert"] = [up for up in result["upsert"] if up.get("source") in enabled
                        and up.get("key", "").split(":", 1)[0] == up.get("source")]
    result["close"] = [c for c in result["close"] if c.get("key", "").split(":", 1)[0] in enabled]
    result["skip"] = [s for s in result["skip"] if s.get("key", "").split(":", 1)[0] in enabled]
    report.sources.extend(result["sources"])
    if dry_run:
        report.dry_items = [merge.clean_upsert(up) for up in result["upsert"]]
        report.dry_closes = result["close"]
        report.ok = True
        return None
    now_iso = iso(now_utc())
    writes = draft_writes(resolved, outcome.tool_calls)
    reads = draft_reads(resolved, outcome.tool_calls)

    def apply(doc):
        keep_own_drafts(doc, result, writes, reads)
        return merge.apply_result(doc, result, iso(started), now_iso)
    report.summary = store.update_items(apply)
    _update_seen(store, result, resolved, started, now_iso)
    status = store.load_status()
    status.update({
        "last_success_at": now_iso, "consecutive_failures": 0, "last_error": None,
        "last_result": {"ok": True, "at": now_iso, "new": len(report.summary.new),
                        "closed": len(report.summary.closed)},
        "sources": report.sources,
    })
    store.save_status(status)
    store.event("check", new=len(report.summary.new), updated=len(report.summary.updated),
                reopened=len(report.summary.reopened), closed=len(report.summary.closed),
                denials=len(outcome.denials))
    report.ok = True
    return None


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
