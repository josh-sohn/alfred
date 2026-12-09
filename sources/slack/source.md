# Slack

Use the tool names listed for `slack` in `context.json`. The search tool's description states
the person's own Slack user id; use it to tell their messages from everyone else's.
`since` is in `context.json` as ISO time and as `since_epoch` (Slack timestamps are epoch
seconds).

## What to look at

1. Direct and group messages: search with `channel_types` set to `im,mpim`, `after` set to
   `since_epoch`, sorted by timestamp.
2. Mentions of the person: search `to:me` with the same `after`.
3. Threads the person is in: search `from:<@their id> is:thread` over the last 7 days. Read a
   thread only when its newest message is someone else's and is newer than `since`.
4. Watched channels: for each channel under "Watched channels" in `PREFERENCES.md`, find it
   with the channel search tool, then read its history with `oldest` set to `since_epoch`.

Skip messages from bots and apps unless `PREFERENCES.md` says otherwise. Page through results
only while they are newer than `since`.

## Keys and markers

- `key`: `slack:<channel id>:<thread ts>`. Use the thread's parent ts, or the message's own ts
  for a message that is not in a thread. One item per thread or message.
- `last_activity`: the ts of the newest message in that thread or conversation.
- `link`: the permalink from the tool result.
- `refs`: `channel_id`, and `thread_ts` set to the thread a reply belongs in: the thread's
  parent ts for a thread, or the message's own ts for a channel message that is not in a
  thread (the reply starts a thread under it). For a direct or group message that is not in a
  thread, leave `thread_ts` out and set `message_ts` instead; the reply goes in the
  conversation.
- `where`: the channel name, or "DM" or "group DM".

## Answered

The person answered when a message from them appears after the ask in that thread, or in the
conversation for a message that is not in a thread. Close with `answered`. For a question to a
group, an answer from someone else closes it with `answered_by_other`.

## Drafts

`drafts_to` is `ask-then-send`: return the reply in `draft` with `"to": "slack"` and
`based_on` set to the ts of the newest message you read. The person chooses later whether
Alfred sends it or they send it themselves. You have no tool that posts, schedules or drafts in
Slack, and you must not look for one.
