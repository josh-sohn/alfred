"""What research found for an item, and the backstop to the drafting rule on audience.

Before drafting a reply, the model looks up what the answer needs and returns the facts it used,
each with the link it came from, in the item's `research` (see instructions/research.md). A fact
the model marks internal may go only to people inside the person's organization: the mail
domains named in preferences.md. A draft is for outsiders when it is a mail draft already in
the mailbox with any recipient outside those domains (or none are named), or any other draft,
including a mail reply not yet written, the model did not mark as internal. Where such a draft
still carries the exact words of an internal fact, found now or in an earlier research for the
same item, Alfred takes them out of the stored draft, leaving a bracketed question, so a chat
reply cannot be sent until the person edits it and a mail draft the session creates from the
stored text leaves them out too. A mail draft already written sits in the mailbox where Alfred
never changes it, so Alfred only warns about it, under the item while it is open. For a draft
the session creates, the agent CLI's prompt shows the person its exact text and recipients
before it is created; when that turn's result is merged at once, Alfred's message at the end
of the turn also names the item and the fact.
"""

from __future__ import annotations

import re

from alfred import merge, sources

ORG_DOMAINS_LINE = re.compile(r"mail domains[^:\n]*:([^\n]*)", re.IGNORECASE)
DOMAIN = re.compile(r"[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE)
ADDRESS_DOMAIN = re.compile(r"@([a-z0-9.-]+)", re.IGNORECASE)
LEFT_OUT = "[internal to your organization: leave it out?]"


def org_domains(preferences_text) -> set:
    """The mail domains of the person's organization, as "About me" in preferences.md names them."""
    match = ORG_DOMAINS_LINE.search(preferences_text or "")
    return {domain.lower() for domain in DOMAIN.findall(match.group(1))} if match else set()


def _inside(domain, org) -> bool:
    return any(domain == own or domain.endswith("." + own) for own in org)


def for_outsiders(draft, org) -> bool:
    """Would anyone outside the organization see this draft?"""
    if merge.in_mailbox(draft) and draft.get("gmail_draft_id"):
        domains = [found.lower() for recipient in draft.get("recipients") or []
                   for found in ADDRESS_DOMAIN.findall(recipient)]
        return not domains or not all(_inside(domain, org) for domain in domains)
    return draft.get("audience") != "internal"


def _words(value):
    """The exact words of a fact's value, matched only where they stand as their own words."""
    return re.compile("%s%s%s" % ("(?<!\\w)" if re.match(r"\w", value) else "", re.escape(value),
                                  "(?!\\w)" if re.search(r"\w$", value) else ""), re.IGNORECASE)


def hold_back(upserts, org, items=()) -> int:
    """Keep internal facts out of each draft for outsiders, as the module says, using what
    research found for the upsert and what it found earlier for the same item in items. Returns
    how many drafts Alfred changed or warned about."""
    stored = {item.get("key"): item.get("research") or {} for item in items}
    caught = 0
    for up in upserts:
        draft, earlier = up.get("draft") or {}, stored.get(up.get("key")) or {}
        reply = dict(draft, to=merge.reply_to(up))
        if not draft.get("text") or not for_outsiders(reply, org):
            continue
        research = up.get("research") or dict(earlier, warnings=[])
        facts = research.get("facts") or []
        leaks = [fact for fact in facts + [f for f in earlier.get("facts") or [] if f not in facts]
                 if fact.get("internal") and (fact.get("value") or "").strip()
                 and _words(fact["value"].strip()).search(draft["text"])]
        if not leaks:
            continue
        caught += 1
        if merge.in_mailbox(reply) and draft.get("gmail_draft_id"):
            research.setdefault("warnings", []).extend(
                "Check the %s draft before sending: it may show someone outside your organization "
                "this internal fact: %s" % (sources.title(reply["to"]), fact.get("text", ""))
                for fact in leaks)
            up["research"] = research
            continue
        for fact in leaks:
            draft["text"] = _words(fact["value"].strip()).sub(LEFT_OUT, draft["text"])
    return caught
