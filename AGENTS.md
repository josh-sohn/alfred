# Working on Alfred

Instructions for coding agents and people changing this repository. (CLAUDE.md links here.)
The instructions a *check* follows live in `instructions/` and `sources/`, not here.

## Hard rules

- **This repository is public. No personal data, ever.** No message text, names, email
  addresses, channel names, customers, employers, workspace or organization ids, or tokens, in
  any file, commit message, branch name, pull request or CI log. Examples and fixtures are
  synthetic, say so, and use `example.com` addresses and ids containing `0000`.
  `scripts/public-safety-check` enforces what it can; enable the hook once per clone with
  `git config core.hooksPath .githooks`.
- **Standard library only, Python 3.9.** It must run on the Python that ships with macOS,
  with nothing installed.
- **Nothing is sent without the person's yes for that one message.** A check never has a send
  tool. A send session has exactly one, behind `alfred/guard.py`, and starts only from a
  keypress in Alfred's app, or from `alfred send`, which the chat session runs only after the
  person approves that exact command, text included, in the agent CLI's prompt.
- Tests run with no account and no network: `python3 -m unittest discover -s tests`.
  Never point a test at a real Slack, mail or Linear account.

## How it fits together

- `alfred/cli.py` is the command. `alfred/app/` is the terminal app `alfred start` opens.
- A check (`alfred/check.py`) copies the instructions, enabled sources, preferences and open
  items into a fresh run folder under the private state directory, starts the harness there
  unattended, and validates the JSON result before `alfred/merge.py` applies it to the list.
  The model never writes Alfred's state files.
- `alfred/harness/<name>.py` knows how one agent CLI runs unattended, names its tools, and
  applies allow and deny lists. `alfred/guard.py` runs before every tool call and blocks
  anything not listed for that session.
- A source is `sources/<name>/source.md` (instructions for the model) plus
  `sources/<name>/source.json` (the service's tool names, sorted by risk).
- Private data lives in `~/.config/alfred` and `~/.local/state/alfred`
  (`ALFRED_CONFIG_DIR`, `ALFRED_STATE_DIR`). `alfred/paths.py` refuses any location inside a
  git work tree.
