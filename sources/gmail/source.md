# Gmail

Use the tool names listed for `gmail` in `context.json`.

## What to look at

1. Search threads with
   `in:inbox after:<since date> -category:promotions -category:social -category:updates -category:forums`.
   Gmail dates are `YYYY/MM/DD` and match by day, so ignore messages older than `since`.
2. Search meeting mail the same way with `(invitation OR invite OR reschedule OR availability)`
   added, so invitations filed under other categories are not missed.

Start with the summary view. Open a thread with the thread tool only when it may need the
person.

## Keys and markers

- `key`: `gmail:<thread id>`.
- `last_activity`: the id of the newest message in the thread. A draft is not a message:
  never count a draft (label `DRAFT`), Alfred's or the person's, as activity.
- `link`: the thread's `viewUrl`.
- `refs`: `{"thread_id": "...", "message_id": "<the message the reply answers>"}`.
- `where`: the subject, shortened.

## Answered

The person answered when the thread has a sent message from them after the ask. A draft, even
one of theirs, is not an answer. Close with `answered`. If the thread no longer exists, close
with `gone`.

## Drafts

`drafts_to` is `mailbox-draft`. Unless `dry_run` is true:

Alfred writes one draft per thread for each round of the conversation, and never reads,
changes or deletes a draft unless the person asks for a fresh draft, which is never part of a
check. `drafts.json` lists the threads whose draft still stands.

- A thread in `drafts.json`: call no draft tool for it, even when new mail arrived, and leave
  `draft` out of the item. Alfred tells the person the draft was written before the latest
  mail.
- Any other thread whose item needs a reply: call the create-draft tool with
  `replyToMessageId` set to the message being answered, `to` set to the people the reply goes
  to, subject `Re: <subject>`, and a plain-text `body`. Return its id as `gmail_draft_id` and
  its `viewUrl` as `url`.

The create-draft tool takes only `replyToMessageId`, `to`, `subject` and a plain-text `body`;
any other argument, such as cc, bcc, HTML or attachments, is blocked, and so is a call without
`replyToMessageId`. Alfred records only a draft the create call made on that item's thread, and
shows the person the body and recipients the call wrote, not what you report. Never read,
change, send, delete or forward drafts, and never send, delete or forward mail. Return `"to": "gmail"`.
When `dry_run` is true, call no draft tool and return the draft text only.

## Anything new?

For the watcher's quick look. Make one search with the query from "What to look at" step 1,
with `after:<since_epoch>` in place of the date (Gmail takes epoch seconds there), asking for
the summary view only. Count the threads whose newest message is newer than `since` and is not
from the person. `newest` is that message's date, as ISO 8601 UTC.
