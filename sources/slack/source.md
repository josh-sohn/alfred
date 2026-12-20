# Slack

Use the tool names listed for `slack` in `context.json`. The search tool's description states
the person's own Slack user id; use it to tell their messages from everyone else's.
`since` is in `context.json` as ISO time and as `since_epoch` (Slack timestamps are epoch
seconds).

## Which channels

Alfred reads every channel the person is a member of, except the channels listed under
"Slack: ignore" in `PREFERENCES.md`, so a channel they join is covered without anyone editing a
list. It also reads the channels listed under "Slack: read in full" there, which they follow
without being a member. An earlier version of Alfred kept these lists under "Ignore" and
"Watched channels"; read any channel listed there the same way. A direct message or a mention
of the person always counts, even in an ignored channel.

## What to look at

Search; do not read channels one by one. Each search below uses `after` set to `since_epoch`
and is sorted by timestamp. Page through results only while they are newer than `since`.

1. Direct and group messages: search with `channel_types` set to `im,mpim`.
2. Mentions of the person: search `to:me`. This one includes ignored channels.
3. Threads the person is in: search `from:<@their id> is:thread` over the last 7 days. Read a
   thread only when its newest message is someone else's and is newer than `since`.
4. Their channels: search with `only_my_channels` set to true and `channel_types` set to
   `public_channel,private_channel`. Add `-in:#<name>` to the query for each ignored channel;
   with none, the query is `after:<since date>` (YYYY-MM-DD). Drop any result from
   an ignored channel that the query let through.
5. Channels read in full: for each one, search `in:#<name>`.

Use the channel listing tool only when you need to know whether the person is a member of a
channel or what a channel id is called. Skip messages from bots and apps unless
`PREFERENCES.md` says otherwise. Open a thread only when a result suggests it may need the
person.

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

## Dates

In the messages you read: a meeting time agreed or proposed with the person, and a deadline
asked of them. `key`: the item's key, or the message's, then `:meeting` or `:deadline`. `link`:
the message's permalink.

## Anything new?

For the watcher's quick look. Search with `after` set to `since_epoch`, sorted by timestamp,
`response_format` set to `concise`, `include_context` set to false, and `limit` 20:

1. `to:me`, which also finds direct mentions in ignored channels.
2. With `only_my_channels` set to true and no `channel_types`, so direct and group messages
   count too: the query as in "What to look at" step 4.
3. For each channel read in full: `in:#<name>`.

Count the distinct messages newer than `since` that are not the person's own and not from a
bot, leaving out ignored channels except for direct mentions. `newest` is the newest one's ts (epoch seconds).
