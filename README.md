# alfred

A butler for your messages. Alfred watches Slack, mail and your other tools, keeps a short
checklist of what needs you, researches each one and drafts the reply. You decide, one key
at a time.

![Alfred's checklist: four open items from Linear, Slack and Gmail, with the Bat-Signal lit](docs/screens/checklist.png)

Every name, message and address in these pictures is made up.

## Why you'll like it

- **One checklist, always on screen.** When it was asked, where, who, and what they need,
  in a clean table, newest first or oldest first. The Bat-Signal is lit while anything is open.
- **The whole message, right there.** An open item shows the email or the thread itself under
  Alfred's summary of the ask, and the earlier messages of the thread one key away.
- **Drafts that did their homework.** Before drafting, Alfred looks up the facts the answer
  needs and lists each one with its link, so you can check it.
- **Decide in one key.** Acknowledge, or respond: send it, change it, or send it yourself.
  Whatever you choose, the item leaves the list.
- **Go through it one by one.** Space opens each item in turn until the list is empty.
- **What's ahead, by connection.** The calendar tab lists the meetings, deadlines and due dates
  Alfred read in what it watches, soonest first under each connection.
- **Ask about anything.** Talk to Alfred about the list or one item for a deeper dive.
- **Replies go back where they came from.** Slack in Slack, Gmail as a Gmail draft.
- **Gotham sleeps when you're done.** Nothing open is a quiet city under the moon.

![One item: the list as a rail on the left, the ask, the message itself, and what Alfred found with links](docs/screens/item.png)

## The promise

Nothing is sent without your yes for that exact text. Alfred never sends mail; a mail reply
becomes a draft in your mailbox only when you choose so. Your data stays on your laptop, with
your own agent CLI, and outside this repository. [SECURITY.md](SECURITY.md) has the detail.

## Setup

The short version is below. For every step in detail, see the
[step-by-step setup guide](docs/setup.md).

You need macOS or Linux with Python 3.9 or later (the one that ships with macOS is fine;
nothing to install), and [Claude Code](https://claude.com/claude-code), signed in, with the
connectors you want (Slack, Gmail, Linear, Jira, Notion, Google Drive, Attio) enabled.

```sh
git clone https://github.com/josh-sohn/alfred
cd alfred
bin/alfred start
```

Put `bin/alfred` on your `PATH` to type just `alfred`. Use a terminal at least 80x20.

The first start walks you through setup in a short chat: which connectors to watch, Slack
channels and mail to ignore, the hours to look, and your name. Each answer is shown as one
`alfred setup` command and runs only when you type **y** and press enter.

**Connecting sources.** Slack, Gmail and Linear are watched by default (and Jira, once you
connect it). Every connection Alfred can look things up in, such as Drive, Notion and Attio, is
read for context when an item needs it. **tab** twice opens the settings tab: everything connected
to your account, each watched or off, how often each watched one is checked, and for each its
own lists of what to read in full and what to ignore; and your hours and name.

![The settings tab: each connection, watched or off, with its lists](docs/screens/settings.png)

To add a source later, connect it in your agent CLI and tell Alfred ("I added Linear").

## Using Alfred

`alfred start` opens the checklist. Alfred checks your watched sources while it is open, and
new items join the list.

| Key | What it does |
|---|---|
| ↑ ↓ | move through the list; on an open item, open the one before or after it |
| Enter | open the highlighted item (or click it, in the list or the rail) |
| Space | go through the items one by one; on an open item, scroll down a page |
| PgUp PgDn | scroll the item or the talk (the mouse wheel too); End jumps to Alfred's latest words |
| e | on an item, show or hide the earlier messages of its thread |
| s | newest first or oldest first (or click the order over the list) |
| t | talk to Alfred (on an item: talk about that item) |
| a | acknowledge: nothing to do, it leaves the list and the next item opens |
| r | respond |
| n | skip to the next item |
| o | open the conversation in your browser or app |
| c | refresh: read the last week of every watched source and every open item again, so nothing missed stays missed (or click refresh in the top bar) |
| tab | the next tab: the checklist, the calendar, the settings |
| esc | back (from an item, to the tab it was opened from) |
| q | quit |

**The calendar.** **tab** from the checklist opens the dates ahead that need you: a meeting
you are invited to or that is being scheduled with you, a deadline asked of you, a due date on
work assigned to you. Each watched connection has its own group, in the settings tab's order,
soonest first, and each date shows when it is (in your time), what it is, who or where it is
from, and its link. **Enter** (or a click) opens the item a date belongs to while it is on the
checklist, else its link; **o** opens the link. Each check and refresh brings the dates up to
date, and a date drops off once it has passed.

![The calendar tab: meetings, deadlines and due dates, grouped by connection](docs/screens/calendar.png)

**Responding.** **r** shows the draft and three choices.

![Respond: 1 Send on behalf of you, 2 Change the message, 3 Send it myself](docs/screens/respond-chat.png)

- Chat: **1** send exactly this text, **2** change the message, **3** send it myself (copies
  the text and opens the thread).
- Mail: **1** create the draft in your mailbox, **2** change the message, **3** create and send
  myself (copies the text, opens the thread, creates nothing).

**Talking to Alfred.** **t** opens a drawer to ask anything. On an open item, ask for more or a
deeper dive: Alfred says where it looked, answers with links, and redrafts if that changes the
reply. Then type **r** and press enter to respond with the new draft.

![Talking about an item: Alfred looked in Linear and Notion, answered with links, and redrafted](docs/screens/talk-item.png)

When the list is empty, Gotham is quiet.

![Nothing open: the city at night under a crescent moon](docs/screens/idle.png)

Prefer your agent CLI's own screen? `alfred start --chat` runs Alfred there instead.

## Asking an orchestrator (optional)

Alfred can ask a tool you run about decisions and work in flight, such as an orchestrator of
agent sessions. That tool must have an inbox: somewhere Alfred can leave a question and later
read a reply. [firstmate](https://github.com/kunchenguid/firstmate)'s inbox works that way. Add
two commands to `~/.config/alfred/config.ini`:

```ini
[orchestrator]
ask_command = /path/to/orchestrator ask --id {request_id}
reply_command = /path/to/orchestrator answers --json
```

For firstmate:

```ini
[orchestrator]
ask_command = /path/to/firstmate/bin/fm-inbox.sh note --request-id {request_id} --json -
reply_command = /path/to/firstmate/bin/fm-inbox.sh receipts --all-pending --all-handled
```

## Alfred in herdr (optional)

Alfred runs in any [herdr](https://herdr.dev) pane and draws on the pane's own background. It
shows up in herdr's agents list and uses herdr's toasts, and never changes your herdr settings
or look. Two extras, if you want them, for your own `~/.config/herdr/config.toml`:

```toml
# A key that pops the list up over any pane.
[[keys.command]]
key = "prefix+a"
type = "popup"
command = "/path/to/alfred/bin/alfred start --popup"
width = "70%"
height = "70%"

# How many things are open, on every tab ("◉ 4 fires"). Put this line in your [ui] table.
[ui]
tab_bar_right = [{ type = "command", command = "/path/to/alfred/bin/alfred status", interval_seconds = 30, timeout_seconds = 2 }]
```

## Licence

MIT. See [LICENSE](LICENSE).
