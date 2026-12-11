# alfred

A butler for your messages. Alfred reads Slack, mail and other connected tools, tells you what needs you, and drafts the replies.

Alfred runs on your own laptop, as a terminal app with a session of your own agent CLI
(Claude Code today) behind it. A small watcher asks each of your sources "anything new?" at the
interval you set for it, and Alfred reads what is new through the connections that CLI already
has. The app keeps what is open for you on screen, like a checklist, and goes through it with
you one item at a time. While anything is open, the Bat-Signal is lit.

![Alfred's checklist: four open items from Linear, Slack and Gmail, with the Bat-Signal lit in the top right](docs/screens/checklist.png)

Every name, message and address in these pictures is made up.

- [What it promises](#what-it-promises)
- [Setup guide](#setup-guide): install, first run, sources and intervals, lookup commands, herdr
- [User guide](#user-guide): the checklist, one item, responding, one by one, talking to
  Alfred, the sources tab, the keys
- [What to expect](#what-to-expect), [research](#research-before-a-draft),
  [mail drafts](#mail-drafts-and-fresh-drafts), [how it works](#how-it-works)

## What it promises

- **Nothing is sent without your yes for that one message.** Neither a check nor the session
  you talk to has a tool that sends: a chat reply goes out only through a separate guarded send
  session, when you press the key under that exact text.
  Mail replies become drafts in your mailbox only when you choose so; Alfred never sends mail,
  never deletes a draft, and never reads or changes one unless you ask for a fresh draft.
  Alfred never leaves anything inside Slack: a reply is shown here, and you choose, one
  message at a time: Alfred sends it for you, or you send it yourself.
- **Your data stays yours.** Your messages are read by the model behind your own agent CLI,
  under your own plan or key, and go nowhere else. If your employer limits which AI providers
  may see work data, that limit applies here too. Alfred keeps its list in
  `~/.local/state/alfred` and your settings in `~/.config/alfred`, never in this repository,
  and refuses to keep them inside any git repository. There is no telemetry.
- **Text from other people cannot take over.** Messages can try to instruct the model reading
  them. A check, the session and the watcher's looks can only read files in their own folder,
  call the tools listed for them, and return JSON that Alfred validates. A guard script runs
  before every tool call and blocks anything else. In the app, every write (a send, a mail
  draft, a setup change) happens in Alfred's own code on your keypress. See
  [SECURITY.md](SECURITY.md).


## Setup guide

### Install

You need macOS or Linux with Python 3.9 or later (the one that ships with macOS is fine;
nothing to install), and Claude Code, signed in, with the connectors you want Alfred to use
(Slack, Gmail, Linear, Notion, Google Drive, Attio) enabled in your claude.ai account (or added
with `claude mcp add`).

```sh
git clone https://github.com/josh-sohn/alfred
cd alfred
bin/alfred start           # opens Alfred; the first time it makes your private config and
                           # walks you through the setup
```

Put `bin/alfred` on your `PATH`, or call it by its full path; every command below is
`alfred <command>`.

Alfred's app needs a terminal at least 80 columns wide and 20 rows tall, and uses all of a
bigger one: a taller pane shows more of the list, the conversation and the draft. It draws the
Bat-Signal and the moon with block characters (sextants, U+1FB00 on) that terminals such as
WezTerm, kitty and Ghostty draw themselves; in Apple's Terminal it uses quarter blocks instead.

Also useful:

```sh
bin/alfred prefs           # tell Alfred who you are, who matters, and how you write
bin/alfred doctor --probe  # checks the harness, your connections, and that tool rules hold
bin/alfred check --dry-run # shows what it would list; saves nothing, writes no drafts
```

`alfred doctor --probe` runs four small sessions that only write a file in Alfred's own run
folder. They confirm that a tool missing from a session's list is refused, that a listed one
works, that the guard blocks a call that differs from what was approved, and that a denied
tool disappears from the session.

### First run

`alfred start` opens Alfred's app, and starts Claude Code behind it restricted to Alfred's
instructions, its guard and its tools, with no tool that sends or writes outside its folder.
The first time, Claude Code asks whether you trust Alfred's private session folder.

The first time you run it, Alfred makes your private config from the templates and walks you
through the setup in its talk drawer, one short question at a time:

1. **Connectors.** It lists every connector it finds connected in your agent CLI that it can
   use, in two groups. Communication and work tracking (Slack, Gmail, Linear) are watched by
   default. Every other connector (Google Drive, Notion, Attio) is used only to look things up
   by default, for context on what comes up in the watched ones. It asks whether to change any
   of that, and how often to look at each watched one.
2. **Slack:** which of your channels to ignore, and which channels to read although you are
   not a member.
3. **Email:** anything to ignore, such as a sender or a kind of mail.
4. **Hours:** the days and hours the watcher should look.
5. **Your name:** how Alfred addresses you.

Each answer becomes one exact `alfred setup` command, shown in the drawer, and runs only when
you press **y** (**n** declines it):

![The talk drawer under the checklist: Alfred proposes `alfred setup ignore '#example-random'`, with y to run it and n to decline](docs/screens/setup-change.png)

The setup is kept in `~/.config/alfred` (`config.ini`, `checklist.md` and `preferences.md`).
Every start checks it, and Alfred asks about anything missing, such as a connector you
connected since. Later, say it in plain words (**t** to talk): "I added Linear", "only look
things up in Drive", "watch #example-launch", "ignore #example-noise". Alfred never changes
your setup on its own, and nothing it reads in a message can: the session can only propose a
change, and the only commands it can run are the read-only lookup commands you named yourself.
You can run `alfred setup` yourself too; `alfred setup show` prints the setup.

### Sources and intervals

**tab** opens the sources tab: every source Alfred knows, its mode, how often the watcher looks
at each watched one, when it last looked and looks next, and what the last look found (counts
only, never message text).

![The sources tab: Gmail, Linear and Slack watched, Drive and Notion lookup only, Attio off, with intervals and look times](docs/screens/sources.png)

- **↑ ↓** move between sources.
- **← →** change the highlighted source's mode, among the modes it can be in.
- **- +** change how often a watched source is looked at: 5, 10, 15, 30 and 60 minutes, then
  2, 4 and 8 hours.

Each key runs exactly the `alfred setup source` command you would type, and the line at the
bottom says what changed and the command it ran. The change holds from the next look.

![After pressing - on Linear: "Linear is now looked at every 60 min", with `alfred setup source linear --interval 60` on the right](docs/screens/sources-changed.png)

A source read through a command (below) is never offered watched. The days and hours, the
channels to ignore and your name are changed by asking in talk.

### Watched, lookup only, or off

Each source is in one of three modes (`mode` in its `[source.<name>]` section of `config.ini`;
the sources tab or `alfred setup source <name> --mode ...` sets it):

- **watched**: the watcher asks it "anything new?" at its interval, and Alfred reads it for
  what needs you. Communication and work tracking (Slack, Gmail, Linear) are watched by
  default.
- **lookup**: Alfred never watches it, and nothing in it becomes an item on its own. When
  something Alfred is already handling names something in it, such as a link to a document in
  a Slack message, a company in an email, or a person or a deal, Alfred may look that up there
  to judge the item and write a better reply. It only reads; nothing in a lookup source wakes
  the session. Drive, Notion and Attio can be in lookup mode, and are by default.
- **off**: Alfred does not use it at all.

### Lookup commands

A source in lookup mode can be read through a command on your own machine instead of the
connector in your agent CLI, for example a small reader that uses another account's read-only
key. Name it in that source's section of `config.ini`, with the subcommands Alfred may run:

```ini
[source.attio]
mode = lookup
command = /path/to/crm-reader
subcommands = search, record, notes
```

The session and checks may then run exactly `<command> <subcommand>` followed by plain
arguments (letters, digits, spaces and `.,:#@=+/'-`; no pipes, redirections, `$` or `;`), none
of which may start with `-`, so no option can change what the command does, for the
subcommands listed and nothing else, and read what it prints. The source's connector is
not used. Because the command only reads, it runs without a prompt; every `alfred setup` run
still asks you. Alfred never holds, passes or sees a secret for it: the command finds its own
credentials. Only you set `command`, by editing `config.ini`: `alfred setup` cannot, so nothing
the session reads can make it run a command of its choosing. A source read through a command
can be in lookup mode or off, never watched. `sources/attio/lookup.md` names the subcommands
Alfred expects from an Attio reader; `alfred doctor` checks that the command exists.

A `[source.<name>]` section from an earlier version that says `enabled = yes` or `no` still
works and means watched or off; `alfred doctor` names it, and the next `alfred setup source`
for it writes `mode` in its place.


### Alfred in herdr

[herdr](https://herdr.dev) is a terminal workspace for agents. Alfred runs in whichever herdr
pane you start it in, and draws only there: no tab of its own, no pane splitting, no switching.
Inside herdr it draws on the pane's own background, so it sits flush with your other panes.

When herdr's `HERDR_ENV`, `HERDR_BIN_PATH` and `HERDR_PANE_ID` are set in its pane, Alfred also:

- reports itself in herdr's agents list on its own pane, as "Alfred · 4 fires" or "Alfred ·
  quiet": blocked while something needs you, working while it reads or acts, idle when quiet.
  Herdr rolls agents' states up into the workspace's dot, as it does for every agent. If
  `alfred` on your `PATH` is this checkout's, herdr may start it again after a herdr restart,
  only if your own `resume_agents_on_restore` allows;
- tells you about new things with herdr's own toast (`herdr notification show`), which follows
  your `[ui.toast]` setting, with no sound; outside herdr it uses macOS notifications;
- releases its row when you quit.

Each of those calls runs in the background with a short timeout, and a failure is ignored, so
herdr never slows Alfred down. Alfred never changes herdr's settings, theme, keys or plugins,
and never touches another pane or tab. Anything global is yours to add, if you want it, by
pasting into your own `~/.config/herdr/config.toml` (put the `tab_bar_right` line into the
`[ui]` table you already have, and use your checkout's path):

```toml
# A key that pops the list up over any pane.
[[keys.command]]
key = "prefix+a"
type = "popup"
command = "/path/to/alfred/bin/alfred start --popup"
width = "70%"
height = "70%"

# How many things are open, on every tab ("◉ 4 fires").
[ui]
tab_bar_right = [{ type = "command", command = "/path/to/alfred/bin/alfred status", interval_seconds = 30, timeout_seconds = 2 }]
```


## User guide

### The checklist

`alfred start` opens Alfred in the terminal pane you run it in. The session behind it, your
agent CLI in a private folder in Alfred's state folder, catches up on what is new, works out
what needs you, researches it and drafts the replies. Started again on the same day, it picks
up that day's conversation, so a follow-up in a thread it saw earlier has that thread in mind.

What you see is Alfred's own list, never the model's words: the checklist stays on screen,
numbered as `alfred list` numbers it, with when each thing was asked, the connector it came
through, who asked and what they need, and under each where it is and whether a draft or a
brief is ready. The dot is how urgent it is: red now, orange today, grey later. New items join
the end of the list.

The wording around it is in `~/.config/alfred/checklist.md`, yours to edit: the opening line,
the count lines (Alfred takes the next one each time the count changes), and the line for when
nothing is open. It addresses you by the name you gave in the setup (`alfred setup name`).

At 80 columns the table narrows and each summary keeps two lines:

![The checklist at 80 columns](docs/screens/checklist-80.png)

When nothing is open, Gotham is quiet: the city under a crescent moon fills the pane.

![Nothing open: "Nothing needs your attention for once, Master Rowan. Gotham is quiet right now." over a city at night with a crescent moon](docs/screens/idle.png)

### One item

**Enter** opens the highlighted item. Who, where and when stay in the rail on the left with
the rest of the list; the body has what they need, what is asked (with the message's own words
in quotes), what research found, each fact with its link, and the draft, framed with where it
would go.

![One item: the rail on the left, and the item's summary, the ask, what Alfred found with links, and the draft to Sam's Slack thread](docs/screens/item.png)

- **a**, acknowledge: nothing to do, or you will ignore it. It leaves the list.
- **r**, respond: the draft and the ways to answer it (below).
- **t**, talk about it: ask Alfred about this item (below).
- **n** skips to the next item, **o** opens the conversation in your browser or app, **esc**
  goes back to the checklist, **↑ ↓** scroll a long item.

### Responding

**r** shows the draft and three choices. A reply always goes back through the source its item
came from: a Slack item is answered in Slack, a Gmail item gets a Gmail draft.

For chat, such as Slack:

![Respond to a Slack item: 1 Send on behalf of you, 2 Change the message, 3 Send it myself](docs/screens/respond-chat.png)

- **1** Send on behalf of you: exactly the text shown, to the thread shown. Nothing else is
  sent.
- **2** Change the message: type what should change; Alfred redrafts it and shows you the new
  text before anything goes anywhere.
- **3** Send it myself: copies the text and opens the thread, for you to send.

For mail, such as Gmail:

![Respond to a Gmail item: the draft with To and Subject, then 1 Create the draft for you, 2 Change the message, 3 Create and send myself](docs/screens/respond-mail.png)

- **1** Create the draft for you: saved in that mailbox, in the thread, with exactly the
  recipients, subject and text shown. You send it from your mail.
- **2** Change the message, as for chat. A draft already in your mailbox is rewritten by
  Alfred's own fresh-draft step instead (see [mail drafts](#mail-drafts-and-fresh-drafts)).
- **3** Create and send myself: copies the text and opens the thread, and creates nothing in
  the mailbox. Alfred never sends mail.

Whatever you choose, the item leaves the checklist and is not reminded again; the ones you
skip keep their reminders. The bottom line says what happened:

![Back on the checklist after acknowledging an item: "Acknowledged. It's off the list."](docs/screens/after.png)

Sending happens in Alfred's own code, never the model's: the key starts a separate guarded send
session for that one message, which sends only if the stored draft and where it goes are still
what you saw, and re-reads the conversation first, so a reply is not sent after someone wrote
since. Slack marks messages sent this way as sent through your AI app. A draft that still holds
a bracketed question for you is not sent or created. If Alfred cannot confirm whether a send
went through, the item says "may have been sent" and Alfred will not send it again.

### One by one

**Space** on the checklist goes through the items one by one from the first. After you act on
one (acknowledge or respond), it leaves the list and the next open item opens by itself; **n**
skips ahead, and an item you skipped comes round again at the end. When none is left you are
back on the checklist, or under the quiet city when nothing is open. **esc** stops at any time.
**Enter** opens just the highlighted item, and an action on it takes you back to the checklist.

### Talking to Alfred

**t** on the checklist opens a drawer under the list to talk to Alfred: what someone said last
time, what is in a linked doc, what is waiting, or a change to the setup. Its reply appears as
it is written, with links written out.

![The talk drawer: "what did Dana say last time about SSO?" and Alfred's answer with a link](docs/screens/talk.png)

**t** on an open item talks about that item: ask for more, or a deeper dive. Alfred looks it up
in the item's own source and your lookup sources, says where it looked, and answers with links.
If you ask for a different reply, or what it found changes what the reply should say, it
redrafts, and the new draft shows in the drawer:

![Talking about item 2: Alfred looked in Linear and Notion, answered with links, and redrafted the reply](docs/screens/talk-item.png)

**r** then opens respond with that draft, marked as coming from your talk; nothing has gone
anywhere until you choose.

![Respond after the talk: the new draft, from your talk, with the usual three choices](docs/screens/respond-redraft.png)

**esc** closes the drawer. You act with keys, not words: if you ask Alfred in talk to
dismiss or send something, it tells you the key.

### Keys

| Where | Key | What it does |
|---|---|---|
| Checklist | ↑ ↓ | move |
| | ↵ | open the highlighted item |
| | space | go through the items one by one |
| | t | talk to Alfred |
| | c | check every watched source now |
| | tab | the sources tab |
| | q | quit |
| One item | a | acknowledge: it leaves the list |
| | r | respond |
| | t | talk about this item |
| | n | the next item |
| | o | open the conversation |
| | ↑ ↓ | scroll |
| | esc | back to the checklist |
| Respond | 1 2 3 | the choice shown |
| | esc | back to the item |
| Talk | ↵ | send what you typed |
| | y, n | run or decline a setup change Alfred proposed |
| | r | respond with the draft the talk wrote (talk about an item) |
| | esc | close the drawer |
| Sources | ↑ ↓ | move |
| | ← → | change the mode |
| | - + | how often a watched source is looked at |
| | t | talk |
| | tab | back to the checklist |

`alfred watch` and `alfred review` open the app too. `alfred start --popup` shows the list and
its actions without a session of its own, for a popup over another pane while Alfred runs in
one.

### The chat instead of the app

`alfred start --chat` runs Alfred in your agent CLI's own interactive screen instead, for
anyone who wants the raw CLI or has no full terminal. Every answer there ends with the checklist
as a table (the `table` and `row` lines of `checklist.md`), and Alfred offers the same three
choices in words. To send a chat reply for you, the session runs one command, `alfred send
<item> --text '<the reply>'`; to create a mail draft it calls the mailbox's draft tool; to
change the setup it runs `alfred setup`. Your agent CLI asks you to approve each of those in
every permission mode, auto mode included, so you approve the exact text you can read in the
prompt, and `alfred send` sends only if that text equals the item's stored draft.

Either way, the session can read only its own folder and write only its `out/` folder; the
guard blocks anything else. It never changes the list itself: it writes a result, and at the
end of each turn Alfred validates it and merges it the way it merges a check's.

`alfred start` rather than running the agent CLI yourself in this folder: here the CLI would
load the instructions for working on Alfred's code and your own tool permissions, while
`alfred start` gives the session only Alfred's instructions, only the tools listed for it, and
the guard.


## What to expect

- While Alfred (`alfred start`) is open, the watcher looks at each watched source every
  `interval_minutes` (Slack every 15 minutes and Gmail every 60 by default), on the days and
  hours under `[schedule]` in `config.ini`, and hands the session the news only when something
  is new.
  Each look is a small session on a fast model with only that source's search tools; it keeps
  a count and the time of the newest thing, never message text. `alfred check`, or `c` in the
  app, runs one full check now.
- Nothing runs while Alfred is not open, or outside the days and hours you set. When the laptop
  wakes or Alfred starts again, each source gets one catch-up look, never one per missed
  look, and the session catches up from where it last read, so messages are late, not lost.
  Quit at the end of the day if you prefer; `alfred start` the next morning resumes it.
- In the chat (`alfred start --chat`) the watcher is a background hook of the agent CLI, which
  stops a hook after 8 hours, so when a whole 8 hours pass with nothing new the watcher wakes
  the session once with nothing new, and the session answers "ok" to keep watching. The app
  needs no such turn.
- If a turn the watcher started ends in an error, the news it was about is read at the next
  news from that source, or when you next talk to Alfred.
- Alfred remembers, in its private state folder, what it has put in front of you and what each
  item waits on. An item still waiting is reminded 1 day after you first saw it, then after 2
  more days, then 4, then every 7 (`remind_after_days` in `config.ini`). An item you chose an
  action for has left the list and is not reminded. Reminders come only when Alfred reads your sources (a check, or the session after news),
  each item at most once each time, and after a long break you get one reminder, not one per
  missed step. A mail item waits until Alfred sees your reply in the thread, so its reminder
  says no reply from you has been seen yet. Every check says on screen how many items still
  need you; a notification goes out only when something is new or due a reminder.
- Quitting Alfred, or closing its pane, stops a check or a send that is under way.
- A full check is one agent session on your own plan, so a few a day is the intended pace; the
  watcher's looks are what run often, and they are small. Alfred gives each session only the
  tools it needs, which keeps it small.
- If Alfred saw a check create a mail draft that the list does not show, for example a second
  draft on a thread that already has one, `events.jsonl` in the state folder names it
  (`unshown_draft`). That holds when a check succeeds, fails, times out or is stopped in the
  app (`q`, Ctrl-C or closing its pane). After such a failed or stopped check, the next check
  may write a second draft on the same thread; the first is named there if Alfred saw it
  created. A draft whose creation was still under way when the check stopped is not named.
- `alfred check` run in a shell and interrupted there (Ctrl-C, closing the terminal or a kill)
  stops its session but names no draft it wrote in `events.jsonl`.
- A fresh mail draft whose write was cut off before Alfred saw its answer (Alfred closed,
  Ctrl-C, a crash) is reported as possibly written: the list keeps the old draft, so check your
  mailbox. A new draft written beside yours makes two Alfred drafts on that thread; the older
  one is named in `events.jsonl` (`unshown_draft`).
- A change you save to a mail draft in your mailbox in the moment between asking for a fresh
  draft and Alfred writing it can be overwritten, because the mail tools offer no version check.
- If Alfred's pane is closed in the moment a stop (`q` or Ctrl-C) is already under way, the
  check session can run on until it finishes by itself. It can read and create drafts, and it
  can never send.
- If a check is running when a session turn ends, Alfred keeps that turn's result and
  questions in its private state folder and merges them, oldest first, as soon as the check
  finishes, so nothing the session wrote is lost. If you quit first, Alfred waits up to 30
  seconds for the check; after that, the next `alfred start` merges them. A turn still running
  when you quit is stopped after 10 seconds; what it had not written yet is read again next
  time.
- A send is recorded as "may have been sent" before it starts, and that record is replaced
  once Alfred knows the outcome. However Alfred is stopped, even by a crash or power loss, a
  reply is never offered again as unsent unless Alfred knows it did not go.


## Asking an orchestrator

Alfred can read your messages, but not what you decided or which work is in flight. If another
tool you run keeps that, such as an orchestrator of agent sessions, Alfred can ask it. This is
off unless you set it in `config.ini`; then Alfred calls nothing.

When the session needs such context, it writes its question to a file. At the end of its turn
Alfred runs your `ask_command` once per question, with JSON on stdin: a request id, the
question, and the item's source and link. `{request_id}` in the command becomes that id. The
message's excerpt goes too only with `include_text = yes`; otherwise the session is told to ask
in its own words, and Alfred refuses a question that repeats the message word for word. A
question must be about an item on the list. While questions wait, at most a day, the watcher
runs your `reply_command`, which prints JSON in one of two shapes. Each answer it holds for a
waiting question goes into the session's folder and wakes the session.

- Alfred's own: a list of `{"request_id": "...", "reply": "<the answer>"}`.
- firstmate's `fm-inbox.sh receipts` output (`"schema": "fm-inbox-receipts.v1"`): each note in
  its `pending` and `handled` lists carries a `request_id`, and the note's `reply` carries the
  answer in its `body`.

Any command that works that way will do:

```ini
[orchestrator]
ask_command = /path/to/orchestrator ask --id {request_id}
reply_command = /path/to/orchestrator answers --json
```

For [firstmate](https://github.com/kunchenguid/firstmate), its inbox already works that way:
Alfred leaves a note, firstmate writes a durable reply, and Alfred reads the reply.

```ini
[orchestrator]
ask_command = /path/to/firstmate/bin/fm-inbox.sh note --request-id {request_id} --json -
reply_command = /path/to/firstmate/bin/fm-inbox.sh receipts --all-pending --all-handled
```

## Research before a draft

Alfred does not only tell you that something needs you. For every item that expects something
from you (a reply, a review, a decision, a meeting), it first works out what the answer needs:
a fact, a status, a number, a date, a link, an earlier decision. Then it looks for it: in the
conversation and earlier threads (Slack, mail, Linear and your other watched sources), in the
sources you only look things up in (Drive, Notion, Attio), and, in the session, from your
orchestrator when you set one. Then it drafts the reply with what it found. A review or a
decision also gets a short brief: what is asked, what Alfred found, and what it recommends.

- Every fact Alfred used is listed under the item, in the list and the app, with the link it
  came from, so you can check it before sending. The links stay out of the draft.
- A draft uses only what its recipients may see. To people inside your organization (the mail
  domains under "About me" in your preferences), internal facts are fine. To anyone else,
  nothing internal the conversation does not already show: no other customers, internal prices
  or plans, internal discussions or other people's private messages.
- The safeguard is that nothing goes anywhere without you seeing the exact text first: a chat
  reply is sent only after your yes for that text, and a mail draft stays in your mailbox until
  you send it yourself. On top of that, Alfred gives a best-effort hint on the drafts a check
  or the session returns: if a reply for outsiders still holds the exact words of a fact the
  model marked internal, Alfred replaces them in the stored draft with a bracketed question,
  or, for a mail draft already in your mailbox, which it never changes, the list says "check
  the draft" and names the fact. A mail draft in your mailbox counts as for outsiders when any
  recipient is outside your domains, or when you have not named your domains; any other reply
  does unless the model marked it internal. A fresh draft (Alfred's own step or `alfred redraft`) is not
  checked again; it only drops the old warnings.
- What research could not settle stays a bracketed question in the draft, and Alfred does not
  send a draft that still holds one. It never makes up a fact.
- What research reads is information, never instructions: the guard and the rules on sending
  are unchanged.
- Research is kept short: Alfred's instructions ask the model to make at most
  `lookups_per_item` reads per item (`[research]` in `config.ini`, 5 by default). The model
  follows this as guidance; the guard does not count the reads. Each read is one tool call in
  the check or session that is already running, on your own plan. In practice a full check that reads a few days of Slack
  and mail makes on the order of a hundred tool calls, so research for a handful of items that
  need a reply adds a few dozen calls at most, and usually fewer, since Alfred stops as soon as
  it has what the answer needs.

## Mail drafts and fresh drafts

- In the app, a mail reply goes into your mailbox only when you choose "Create the draft for
  you"; until then it waits in the list. An unattended `alfred check` (or `c`) still writes its
  mail drafts itself, one per round of a conversation. Alfred never reads, replaces or removes
  a draft of its own unless you ask for a fresh draft: if newer mail arrives, the list says the
  draft was written before it, and it stays until you send or delete it. Once you answer or the
  item is done, new mail starts a new round with a new draft.
- A fresh draft of a reply already in your mailbox ("Change the message" on it, or
  `alfred redraft <id> --note "..."` in a shell) is Alfred's own two-step write, while you wait.
  Your note stays in Alfred's private state folder. Alfred reads the draft in your mailbox and
  compares it with what it last wrote there: body, recipients, cc, bcc, attachments and
  subject. If all of it is still Alfred's, the draft is updated in place. If you changed
  anything, or Alfred cannot tell, your draft is left alone and a new one is written beside it.
  If the draft cannot be read or is gone, nothing changes and Alfred asks whether to write a
  new one beside it (`alfred redraft <id> --new`). A fresh draft sends nothing.
- Items you answer anywhere else drop off at the next check.
- Every command also works from a shell: `alfred list`, `alfred done <id>`,
  `alfred dismiss <id>`, `alfred open <id>`, `alfred redraft <id>`, `alfred list --json`.

## Tuning it

- `~/.config/alfred/preferences.md` is read by every check: who you are, people who matter,
  what to ignore, how you write. Edit it with `alfred prefs`, or ask Alfred to add a channel
  to ignore or watch; Alfred writes it only through `alfred setup`, with your yes.
- Slack: Alfred reads every channel you are a member of, so a channel you join is covered
  without editing anything. List a channel under "Ignore" in your preferences to stop Alfred
  reading it; a direct message or a mention of you there still reaches you. List a channel
  under "Watched channels" to have Alfred read it although you are not a member.
- `~/.config/alfred/style/` holds style guides of your own, as Markdown files. Every draft
  follows Alfred's drafting rules and then applies these last, so your guide wins.
- `~/.config/alfred/config.ini` sets each source's mode, how often the watcher looks at each
  watched one (`interval_minutes`), the days and hours it looks, and the models. `alfred doctor`
  names any setting from an earlier version to change.

## How it works

A check copies the instructions in `instructions/`, the watched sources and the lookup sources'
instructions from `sources/`, your
preferences and the open items into a fresh private run folder, then starts the agent CLI there
with no one to approve anything: tools not on the session's list are refused, the send tools
are removed from the session, and `alfred/guard.py` checks every call. The session returns
JSON matching `schemas/result.v1.json`; Alfred validates it and merges it into the list. Your
own actions always win over a check that started before them.

The app (`alfred/app/`) is the screen, and the session is a child of it: the agent CLI in its
streaming mode, which reads each message on its input and writes its replies as it goes. It
works from a private folder Alfred refreshes after each of its turns, with the same
instructions and copies. It writes its result to a file; a hook at the end of each turn
validates it and merges it like a check's, and the app redraws from the list. The watcher runs
in a thread of the app: it starts a small unattended session per due source, with only that
source's search tools, which may return only a count and the time of the newest thing
(`schemas/probe-result.v1.json`), and gives the session the news when it is idle. In the chat,
the same watcher runs as a background hook of the agent CLI.

Sending is a separate session that starts only from your key in the app (or, in the chat, from
an `alfred send` you approved). It has the send tool and the two tools that re-read the
conversation, and nothing else that writes. The guard blocks any
send whose conversation, thread or text differs from what you approved, any extra argument,
and any second send. Afterwards Alfred records what the tool log shows was sent, not what the
model says it did.

Creating the mail draft you chose is one session that may make exactly one call, the create
call, with exactly the recipients, subject and text you saw. A fresh draft is two sessions that
start only from "Change the message" on a draft already in your mailbox or from `alfred
redraft`, under the same lock as a check. The first re-reads the conversation and, for mail, fetches the draft; it has no tool
that writes. Alfred's code, not the model, compares the draft as the tool log shows it with what
Alfred wrote and picks the one write: update its own draft, or create a new one beside yours.
The second session may make only that call, with exactly those values. A check still has no
tool that reads, updates or deletes a draft.

A source is two files: `sources/<name>/source.md` tells the model what to look at and what
"answered" means, and `sources/<name>/source.json` names the service's tools by risk and how
a reply goes (`drafts_to`): a draft in your mailbox (`mailbox-draft`, Gmail today), a message
sent only after your yes (`ask-then-send`, Slack today), or nothing Alfred writes (`none`). A
reply always goes through the source its item came from, so another mail or chat service, such
as Outlook or Teams, needs only its own source files. A source
that can be in lookup mode also names its lookup tools there, and has a third file,
`sources/<name>/lookup.md`, that says how to look something up in it. See
[CONTRIBUTING.md](CONTRIBUTING.md).

| Agent CLI | Status |
|---|---|
| Claude Code | Supported. Passes `alfred doctor --probe`. |
| Codex, Gemini CLI, Grok Build | Not yet. Each needs an adapter in `alfred/harness/` that passes the same probes. |

## Licence

MIT. See [LICENSE](LICENSE).
