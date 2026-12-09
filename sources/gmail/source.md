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

Alfred keeps at most one of its own drafts on a thread and never changes one. `drafts.json`
lists the draft Alfred made for each thread it remembers, open or closed.

- A thread with no entry in `drafts.json`: call the create-draft tool with `replyToMessageId`
  set to the message being answered, `to` set to the people the reply goes to, subject
  `Re: <subject>`, and a plain-text `body`. Return its id as `gmail_draft_id` and its
  `viewUrl` as `url`.
- A thread with an entry, when the item needs a reply: read that draft with the get-draft tool
  first. If it exists, call no draft tool and leave `draft` out of the item. If the tool says
  it was not found (it was sent or deleted), create a new draft as above. If the read fails in
  any other way, create nothing and leave `draft` out. Alfred tells the person which happened.
- A thread with an entry and nothing new: call no draft tool, and leave `draft` out.

The get-draft tool works only on the drafts in `drafts.json`. The create-draft tool takes only
`replyToMessageId`, `to`, `subject` and a plain-text `body`; any other argument, such as cc,
bcc, HTML or attachments, is blocked, and so is a call without `replyToMessageId`. Alfred
records only a draft the create call made on that item's thread, and shows the person the body
and recipients the call wrote, not what you report. Never change, send, delete or forward mail
or drafts. Return `"to": "gmail"`.
When `dry_run` is true, call no draft tool and return the draft text only.
