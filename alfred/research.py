"""What research found for an item, and the backstop to the drafting rule on audience.

Before drafting a reply, the model looks up what the answer needs and returns the facts it used,
each with the link it came from, in the item's `research` (see instructions/research.md). A fact
the model marks internal may go only to people inside the person's organization: the mail
domains named in preferences.md. A draft is for outsiders when it is a mail draft with any
recipient outside those domains (or none are named), or any other draft the model did not mark
as internal. Where such a draft still carries the exact words of an internal fact, Alfred takes
them out of a chat reply, leaving a bracketed question so it cannot be sent unedited, and warns
about a mail draft, which already sits in the mailbox where Alfred never changes it.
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
    if merge.in_mailbox(draft):
        domains = [found.lower() for recipient in draft.get("recipients") or []
                   for found in ADDRESS_DOMAIN.findall(recipient)]
        return not domains or not all(_inside(domain, org) for domain in domains)
    return draft.get("audience") != "internal"


def hold_back(upserts, org) -> int:
    """Keep internal facts out of each draft for outsiders, as the module says. Returns how many
    drafts Alfred changed or warned about."""
    caught = 0
    for up in upserts:
        draft, research = up.get("draft") or {}, up.get("research") or {}
        if not draft.get("text") or not for_outsiders(draft, org):
            continue
        leaks = [fact for fact in research.get("facts") or []
                 if fact.get("internal") and (fact.get("value") or "").strip()
                 and fact["value"].strip().lower() in draft["text"].lower()]
        if not leaks:
            continue
        caught += 1
        if merge.in_mailbox(draft):
            research.setdefault("warnings", []).extend(
                "Check the %s draft before sending: it may show someone outside your organization "
                "this internal fact: %s" % (sources.title(draft["to"]), fact.get("text", ""))
                for fact in leaks)
            up["research"] = research
            continue
        for fact in leaks:
            draft["text"] = re.sub(re.escape(fact["value"].strip()), LEFT_OUT, draft["text"],
                                   flags=re.IGNORECASE)
    return caught
