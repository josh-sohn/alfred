# alfred

A butler for your messages. Alfred reads Slack, mail and other connected tools, tells you what needs you, and drafts the replies.

Alfred runs on your own laptop, as a session of your own agent CLI (Claude Code today) that
you start and can talk to. A small watcher asks each of your sources "anything new?" at the
interval you set for it, and wakes Alfred only when something is. Alfred reads what is new
through the connections that CLI already has, and keeps one list of what needs you, each item
with a drafted reply. The list also lives in a terminal pane:

```
Alfred  |  3 need you  |  last check 11:30 ok  |  watching

now   9hv  Gmail  meeting Confirm Thursday's sync (Sync next week, 3d)            draft in Gmail
                          Gmail draft to pat@example.com
today nev  Slack  review  Review the launch checklist (#example-launch, 26h)      needs your choice
later fzg  Slack  fyi     Question about the launch date (#example-team, 2h)

r:review o:open d:done x:dismiss f:redraft c:check p:prefs q:quit
```

## What it promises

- **Nothing is sent without your yes for that one message.** Neither a check nor the session
  you talk to has a tool that sends: a chat reply goes out only through a separate guarded send
  session, after you approve that exact text.
  Mail replies become drafts in your mailbox; Alfred never sends mail, never deletes a draft,
  and never reads or changes one unless you ask for a fresh draft. Alfred never leaves anything
  inside Slack: a reply is shown here, and Alfred asks whether to send it, one message at a
  time. You choose: Alfred sends it for you, or you send it yourself.
- **Your data stays yours.** Your messages are read by the model behind your own agent CLI,
  under your own plan or key, and go nowhere else. If your employer limits which AI providers
  may see work data, that limit applies here too. Alfred keeps its list in
  `~/.local/state/alfred` and your settings in `~/.config/alfred`, never in this repository,
  and refuses to keep them inside any git repository. There is no telemetry.
- **Text from other people cannot take over.** Messages can try to instruct the model reading
  them. A check, the session and the watcher's looks can only read files in their own folder,
  call the read and draft tools listed for them, and return JSON that Alfred validates. A guard script runs before every tool call
  and blocks anything else. See [SECURITY.md](SECURITY.md).

## What to expect

- While the session (`alfred start`) is open, the watcher looks at each watched source every
  `interval_minutes` (Slack every 15 minutes and Gmail every 60 by default), on the days and
  hours under `[schedule]` in `config.ini`, and wakes the session only when something is new.
  Each look is a small session on a fast model with only that source's search tools; it keeps
  a count and the time of the newest thing, never message text. `alfred check`, or `c` in the
  pane, runs one full check now.
- Nothing runs while no session is open, or outside the days and hours you set. When the laptop
  wakes or the session starts again, each source gets one catch-up look, never one per missed
  look, and the session catches up from where it last read, so messages are late, not lost.
- The agent CLI stops a background hook after 8 hours, so when a whole 8 hours pass with
  nothing new (overnight, a weekend) the watcher wakes the session once with nothing new, and
  the session answers "ok" to keep watching. That is one short turn on your plan. Close the
  session at the end of the day if you prefer; `alfred start` the next morning resumes it.
- If a turn the watcher woke ends in an error, the news it was woken for is read at the next
  news from that source, or when you next talk to the session.
- Alfred remembers, in its private state folder, what it has put in front of you and what each
  item waits on. An item still waiting is reminded 1 day after you first saw it, then after 2
  more days, then 4, then every 7 (`remind_after_days` in `config.ini`). After you choose to
  send a Slack reply yourself, Alfred reminds you 4 hours later if your reply has not shown up.
  Reminders come only when Alfred reads your sources (a check, or the session after news),
  each item at most once each time, and after a long break you get one reminder, not one per
  missed step. A mail item waits until Alfred sees your reply in the thread, so its reminder
  says no reply from you has been seen yet. Every check says in the pane how many items still
  need you; a notification goes out only when something is new or due a reminder.
- Closing the pane stops a check or a send that is under way.
- A full check is one agent session on your own plan, so a few a day is the intended pace; the
  watcher's looks are what run often, and they are small. Alfred gives each session only the
  tools it needs, which keeps it small.
- If Alfred saw a check create a mail draft that the list does not show, for example a second
  draft on a thread that already has one, `events.jsonl` in the state folder names it
  (`unshown_draft`). That holds when a check succeeds, fails, times out or is stopped in the
  pane (`q`, Ctrl-C or closing the pane). After such a failed or stopped check, the next check
  may write a second draft on the same thread; the first is named there if Alfred saw it
  created. A draft whose creation was still under way when the check stopped is not named.
- `alfred check` run in a shell and interrupted there (Ctrl-C, closing the terminal or a kill)
  stops its session but names no draft it wrote in `events.jsonl`.
- A fresh mail draft whose write was cut off before Alfred saw its answer (the pane closed,
  Ctrl-C, a crash) is reported as possibly written: the list keeps the old draft, so check your
  mailbox. A new draft written beside yours makes two Alfred drafts on that thread; the older
  one is named in `events.jsonl` (`unshown_draft`).
- A change you save to a mail draft in your mailbox in the moment between asking for a fresh
  draft and Alfred writing it can be overwritten, because the mail tools offer no version check.
- If the pane is closed in the moment a stop (`q` or Ctrl-C) is already under way, the check
  session can run on until it finishes by itself. It can read and create drafts, and it can
  never send.
- Pressing Ctrl-C twice in the pane while a check is running can leave that check's session
  to finish on its own; a check session can never send.
- If a check is running when a session turn ends, Alfred keeps that turn's result and
  questions in its private state folder and merges them, oldest first, as soon as the check
  finishes, so nothing the session wrote is lost. If you close the session first, Alfred waits
  up to 30 seconds for the check; after that, the next `alfred start` merges them.
- A send is recorded as "may have been sent" before it starts, and that record is replaced
  once Alfred knows the outcome. However Alfred is stopped, even by a crash or power loss, a
  reply is never offered again as unsent unless Alfred knows it did not go.

## Setup

You need macOS or Linux with Python 3.9 or later (the one that ships with macOS is fine;
nothing to install), and Claude Code, signed in, with the connectors you want Alfred to use
(Slack, Gmail, Linear, Notion, Google Drive, Attio) enabled in your claude.ai account (or added
with `claude mcp add`). The first time, Claude Code asks whether you trust Alfred's private
session folder.

```sh
git clone https://github.com/josh-sohn/alfred
cd alfred
bin/alfred start           # first use: makes your private config and walks you through setup
bin/alfred watch           # the list, in another terminal pane
```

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

## First use

`alfred start` is how you start Claude as Alfred: it launches Claude Code restricted to
Alfred's instructions, its guard and its tools, with no tool that sends.

The first time you run `alfred start`, Alfred makes your private config from the templates
and walks you through the setup in the session. It lists every connector it finds connected in
your agent CLI that it can use, in two groups. Communication and work tracking (Slack, Gmail,
Linear) are watched by default. Every other connector (Google Drive, Notion, Attio) is used
only to look things up by default, for context on what comes up in the watched ones. Alfred
asks whether to change any of that, making a connector watched, lookup only or off, and how
often to look at each watched one. Then Slack: which of your
channels to ignore, and which channels to read although you are not a member. Then email, the
days and hours to watch, and how Alfred should address you. The setup is kept in
`~/.config/alfred` (`config.ini`, `checklist.md` and `preferences.md`). The template sets up
Slack and Gmail; every other connector gets a section in `config.ini` once you decide on it.
Every start checks the setup, and Alfred asks about anything missing, such as a connector you
connected since.

Later, say it in plain words: "I added Linear", "only look things up in Drive",
"watch #example-launch", "ignore #example-noise".
Alfred shows you the change as one `alfred setup` command, and your agent CLI asks you to
approve that exact command before anything is written. It asks even in a permission mode that
approves commands by itself, such as auto mode: Alfred's guard puts every `alfred setup` run to
you. Alfred never changes your setup on its own, and nothing it reads in a message can: the
other commands the session can run are `alfred send`, also only with your yes, and the
read-only lookup commands you named yourself, and it can run `alfred setup` only with your yes. You can run `alfred setup` yourself too;
`alfred setup show` prints the setup.

## Watched, lookup only, or off

Each source is in one of three modes (`mode` in its `[source.<name>]` section of `config.ini`;
`alfred setup source <name> --mode ...` sets it):

- **watched**: the watcher asks it "anything new?" at its interval, and Alfred reads it for
  what needs you. Communication and work tracking (Slack, Gmail, Linear) are watched by
  default.
- **lookup**: Alfred never watches it, and nothing in it becomes an item on its own. When
  something Alfred is already handling names something in it, such as a link to a document in
  a Slack message, a company in an email, or a person or a deal, Alfred may look that up there
  to judge the item and write a better reply. It only reads; nothing in a lookup source wakes
  the session. Drive, Notion and Attio can be in lookup mode, and are by default.
- **off**: Alfred does not use it at all.

### Looking up through a local command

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

## Alfred as a session

`bin/alfred start` starts Alfred as a session you talk to: your agent CLI, interactive, in a
private folder in Alfred's state folder. It catches up on what is new, tells you what needs you,
and drafts the replies the way a check does: mail replies become drafts in your mailbox, Slack
replies wait in the list for your choice. Ask it about anything on the list or in your sources.
Started again on the same day, it picks up that day's conversation, so a follow-up in a thread
it saw earlier has that thread in mind.

Every answer the session gives ends with what is open for you, as a numbered table: when, the
connector, who, and what it is about. The pane and `alfred list` show the same numbers. The
wording around it is in `~/.config/alfred/checklist.md`, yours to edit: a greeting, a count line
that changes each time so it does not go stale, the table's columns, and the line for when
nothing is open. It addresses you by the name you give in the setup (`alfred setup name`).

Alfred then offers to go through the items one by one: for each, what is asked and what its
research found, with links, and your choice. Acknowledge closes it: nothing to do. Respond
shows the researched draft and three options, through the connector the item came from:

- Chat, such as Slack: 1) Send on your behalf, 2) Change the message, 3) Send myself.
- Mail, such as Gmail: 1) Create the draft for you, 2) Change the message, 3) Create and send
  myself.

"Send on your behalf" sends that exact text from the session (see below). "Create the draft for
you" saves it as a draft in your mailbox; your agent CLI asks you to approve that write, and
Alfred never sends mail. "Change the message" takes your note, redrafts, and offers the same
three again. "Send myself" and "Create and send myself" show the text for you to copy; Alfred
writes nothing to the chat or your mailbox. An item you chose for leaves the checklist at once
and is not reminded again; the others keep their reminders. New items that arrive meanwhile
join the end of the checklist. The session prepares research and draft text ahead of time, so a
choice is quick, but it writes no mail draft until you choose to create it; an unattended
`alfred check` still writes its drafts.

The session has no tool that sends. To send a chat reply for you, it runs one command,
`alfred send <item> --text '<the reply>'`, whose arguments carry the item and the exact text.
Alfred's guard makes your agent CLI ask you to approve that command in every permission mode,
auto mode included, so you approve the exact text you can read in the prompt. The command sends
only if that text equals the item's stored draft, and then only through the same separate,
guarded send session as `alfred review`, once, with the "may have been sent" record written
before the send and settled from the tool log afterwards. You can also send from `alfred
review` in another terminal (or `r` in `alfred watch`), as before.

The other commands the session can run are `alfred setup`, which your agent CLI also asks you
to approve each time, and any read-only lookup commands you named in `config.ini`. It can read
only its own folder and write only its `out/` folder; the guard blocks anything else. It never
changes the list itself: it writes a result, and at the end of each turn Alfred validates it and
merges it the way it merges a check's.

`alfred start` rather than running the agent CLI yourself in this folder: here the CLI would
load the instructions for working on Alfred's code and your own tool permissions, while
`alfred start` gives the session only Alfred's instructions, only the tools listed for it, and
the guard.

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

- Every fact Alfred used is listed under the item, in the list and the pane, with the link it
  came from, so you can check it before sending. The links stay out of the draft.
- A draft uses only what its recipients may see. To people inside your organization (the mail
  domains under "About me" in your preferences), internal facts are fine. To anyone else,
  nothing internal the conversation does not already show: no other customers, internal prices
  or plans, internal discussions or other people's private messages. Alfred's own code backs
  this up: if a reply for outsiders still holds the exact words of a fact the model marked
  internal, now or in earlier research for the same item, Alfred replaces them in the stored
  draft with a bracketed question. A chat reply then cannot be sent until you edit it, and a
  mail draft the session creates for you uses that stored text. For a mail draft already in
  your mailbox, which Alfred never changes, the list says "check the draft" and names the fact.
  A mail draft the session creates is shown to you, exact text and recipients, in your agent
  CLI's prompt before it is created, whatever its permission mode; when that turn's result is
  merged at once, Alfred's message at the end of the turn also names the item and the fact.
  A mail draft in your mailbox counts as for outsiders when any recipient is outside your
  domains, or when you have not named your domains; any other reply does unless the model
  marked it internal.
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

## Using the list

- `r` walks through Slack replies one at a time, showing the exact text and the conversation
  and thread it goes to:
  - `s` sends it for you, exactly as shown. If a check changed the draft while you were reading
    it, Alfred shows it again instead of sending. Alfred re-reads the conversation first and
    does not send if someone wrote since the draft or you already replied. A draft that still
    holds a bracketed question for you is not sent. Slack marks messages sent this way as sent
    through your AI app. If Alfred cannot confirm whether a send went through, the item stays
    marked "may have been sent" and Alfred will not send it again.
  - `m` copies the draft and opens the conversation, so you send it yourself.
  - `e` edits it, `x` dismisses it, `n` leaves it for later.
- Mail replies are already drafts in your mailbox; send or change them there. The list shows
  who each one is addressed to. Alfred writes one draft per round of a conversation and never
  reads, replaces or removes it unless you ask for a fresh draft: if newer mail arrives, the
  list says the draft was written before it, and it stays until you send or delete it. Once you
  answer or mark the item done, new mail starts a new round with a new draft.
- `f` writes a fresh draft of an item's reply while you wait, optionally with a note on what to
  change (`alfred redraft <id> --note "..."`). Your note stays in Alfred's private state folder.
  For mail, Alfred reads the draft in your mailbox and compares it with what it last wrote
  there: body, recipients, cc, bcc, attachments and subject. If all of it is still Alfred's, the
  draft is updated in place. If you changed anything, or Alfred cannot tell, your draft is left
  alone and a new one is written beside it. If the draft cannot be read or is gone, nothing
  changes and Alfred offers to write a new one (`alfred redraft <id> --new`). For Slack, the new
  text replaces the one in the list and waits for your choice again. A fresh draft sends
  nothing.
- `d` done, `x` dismiss, `o` open. Items you answer anywhere else drop off at the next check.
- Every command also works from a shell: `alfred list`, `alfred done <id>`,
  `alfred dismiss <id>`, `alfred redraft <id>`, `alfred list --json`.

## Tuning it

- `~/.config/alfred/preferences.md` is read by every check: who you are, people who matter,
  what to ignore, how you write. Edit it with `alfred prefs`, or ask the session to add a
  channel to ignore or watch; Alfred writes it only through `alfred setup`, with your yes.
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

The session you start works from a private folder Alfred refreshes after each of its turns,
with the same instructions and copies. It writes its result to a file; a hook at the end of
each turn validates it and merges it like a check's. Another hook runs the watcher in the
background after each turn: it starts a small unattended session per due source, with only
that source's search tools, which may return only a count and the time of the newest thing
(`schemas/probe-result.v1.json`), and it wakes the session when one of them reports news.

Sending is a separate session that starts only when you press `s`. It has the send tool and the
two tools that re-read the conversation, and nothing else that writes. The guard blocks any
send whose conversation, thread or text differs from what you approved, any extra argument,
and any second send. Afterwards Alfred records what the tool log shows was sent, not what the
model says it did.

A fresh draft is two sessions that start only from `f` or `alfred redraft`, under the same lock
as a check. The first re-reads the conversation and, for mail, fetches the draft; it has no tool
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
