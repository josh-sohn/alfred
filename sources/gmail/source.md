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
- An item that has a `gmail_draft_id` and new activity: fetch the draft first. If its body no
  longer matches the draft text in `open-items.json`, the person edited it: leave it alone.
  Otherwise call the update-draft tool with that `draftId` and the new body.
- An item that has a `gmail_draft_id` and no new activity: do not touch it, and leave `draft`
  out of the item; Alfred keeps the one it has.

The draft tools take only `replyToMessageId` (create) or `draftId` (update), `to`, `subject`
and a plain-text `body`; any other argument, such as cc, bcc, HTML or attachments, is blocked.
The create-draft tool is blocked without `replyToMessageId`, and the update-draft tool works
only on drafts Alfred made. Alfred shows the person the body and recipients the tool calls
wrote, not what you report. Never send, delete or forward mail. Return `"to": "gmail"`.
When `dry_run` is true, call no draft tool and return the draft text only.
