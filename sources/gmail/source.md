# Gmail

Use the tool names listed for `gmail` in `context.json`.

## What to look at

1. Search threads with
   `in:inbox after:<since date> -category:promotions -category:social -category:updates -category:forums`.
   Gmail dates are `YYYY/MM/DD` and match by day, so ignore messages older than `since`.
2. Search meeting mail the same way with `(invitation OR invite OR reschedule OR availability)`
   added, so invitations filed under other categories are not missed.
3. For each label or sender under "Gmail: read in full" in `PREFERENCES.md`, search
   `label:<label> after:<since date>` or `from:<sender> after:<since date>`, wherever the mail
   is filed, and judge it as mail to the person.

Start with the summary view. Open a thread with the thread tool only when it may need the
person. Skip the senders and kinds of mail under "Gmail: ignore" in `PREFERENCES.md` (and, from
an earlier version of Alfred, any under "Ignore").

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

`drafts_to` is `mailbox-draft`: the draft goes into the mailbox only when the person chooses
so, never as part of a check. Alfred keeps one draft per thread for each round of the
conversation. `drafts.json` lists the threads that already have one that still stands.

- A thread in `drafts.json`: leave `draft` out of the item, even when new mail arrived. Alfred
  tells the person the draft was written before the latest mail.
- Any other thread whose item needs a reply: return the reply in `draft` with `"to": "gmail"`,
  a plain-text `text`, `recipients` set to the addresses the reply goes to, and `subject` set to
  `Re: <subject>`. Set `refs.message_id` to the message being answered.

Only in the chat session, once the person chose to have the draft created: call the
create-draft tool with `replyToMessageId` set to that message, `to` and `subject` as in the
stored draft, and its text as a plain-text `body`. Return its id as `gmail_draft_id` and its
`viewUrl` as `url`. The tool takes only those four arguments; any other, such as cc, bcc, HTML
or attachments, is blocked, and so is a call without `replyToMessageId`. Alfred records only a
draft the create call made on that item's thread, and shows the person the body and recipients
the call wrote, not what you report.

Never read, change, send, delete or forward drafts, and never send, delete or forward mail.

## Dates

In the mail you read, including the meeting mail of step 2: a meeting the person is invited to
or that is being scheduled with them, and a deadline asked of them. `key`:
`gmail:<thread id>:meeting` or `gmail:<thread id>:deadline`. A meeting they declined, or that
was cancelled, goes in `dates_gone`.

## Anything new?

For the watcher's quick look. Make one search with the query from "What to look at" step 1,
with `after:<since_epoch>` in place of the date (Gmail takes epoch seconds there), asking for
the summary view only. Count the threads whose newest message is newer than `since` and is not
from the person. `newest` is that message's date, as ISO 8601 UTC.
