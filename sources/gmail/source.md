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
- `last_activity`: the id of the newest message in the thread.
- `link`: the thread's `viewUrl`.
- `refs`: `{"thread_id": "...", "message_id": "<the message the reply answers>"}`.
- `where`: the subject, shortened.

## Answered

The person answered when the thread has a message from them after the ask. Close with
`answered`. If the thread no longer exists, close with `gone`.

## Drafts

`drafts_to` is `mailbox-draft`. Unless `dry_run` is true:

- An item with no `gmail_draft_id` in `open-items.json`: call the create-draft tool with
  `replyToMessageId` set to the message being answered, `to` set to the people the reply goes
  to, subject `Re: <subject>`, and a plain-text `body`. Return its id as `gmail_draft_id` and
  its `viewUrl` as `url`.
- An item that has a `gmail_draft_id`: call no draft tool for it, even when new mail arrived,
  and leave `draft` out of the item. The draft is the person's now; Alfred keeps the one it
  has and tells them when newer mail came after it.

The create-draft tool takes only `replyToMessageId`, `to`, `subject` and a plain-text `body`;
any other argument, such as cc, bcc, HTML or attachments, is blocked, and so is a call without
`replyToMessageId`. Alfred shows the person the body and recipients the tool call wrote, not
what you report. Never change, send, delete or forward mail or drafts. Return `"to": "gmail"`.
When `dry_run` is true, call no draft tool and return the draft text only.
