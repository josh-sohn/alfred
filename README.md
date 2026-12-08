# alfred

A butler for your messages. Alfred reads Slack, mail and other connected tools, tells you what needs you, and drafts the replies.

Alfred runs in a terminal pane on your own laptop. A few times a day it starts your own agent
CLI (Claude Code today) unattended, reads what is new through the connections that CLI already
has, and keeps one list of what needs you, each item with a drafted reply.

## Promises

- **Nothing is sent without your yes for that one message.** Mail replies become drafts in your
  mailbox. For a Slack reply you choose each time: Alfred sends it for you, or you send it.
- **Your data stays yours.** Messages are read by the model behind your own agent CLI, under your
  own plan or key, and go nowhere else. Alfred keeps its list in `~/.local/state/alfred` and
  your settings in `~/.config/alfred`, never in this repository. There is no telemetry.

## Status

Early. `alfred init` and `alfred doctor` work; checks, the list and drafting come next.

```sh
git clone https://github.com/josh-sohn/alfred
cd alfred
bin/alfred init
bin/alfred doctor --probe
```

## Licence

MIT. See [LICENSE](LICENSE).
