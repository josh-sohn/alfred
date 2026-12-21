# Setting up Alfred, step by step

This takes about ten minutes. Every name and channel below is an example.

## 1. Check what you need

- macOS or Linux with Python 3.9 or later. The Python that ships with macOS is fine; Alfred
  installs nothing.
- [Claude Code](https://claude.com/claude-code), installed and signed in.
- A terminal at least 80 columns wide and 20 rows tall. Bigger is better: a taller pane shows
  more of the list and the draft. WezTerm, kitty and Ghostty draw the Bat-Signal and the moon
  sharpest; Apple's Terminal works too, with slightly coarser blocks.

## 2. Connect your tools in Claude Code

Alfred reads your messages through the connectors your agent CLI already has. Enable the ones
you want in your claude.ai account (or add them with `claude mcp add`):

- To watch: Slack, Gmail, Linear, Jira.
- To look things up in: Google Drive, Notion, Attio.

You can add more later.

## 3. Get Alfred

```sh
git clone https://github.com/josh-sohn/alfred
cd alfred
```

Put `bin/alfred` on your `PATH` so you can type `alfred` from anywhere, for example:

```sh
ln -s "$PWD/bin/alfred" ~/.local/bin/alfred
```

Otherwise call it by its full path; every command below is `alfred <command>`.

## 4. Check the connections

```sh
alfred init
alfred doctor
```

`alfred init` makes Alfred's private folders and settings. `alfred doctor` checks Claude Code,
the connectors Alfred can use, and those folders, and says what to fix. `alfred doctor --probe`
also runs a few small, content-free sessions that prove the tool rules hold.

## 5. Start Alfred

```sh
alfred start
```

If you run `alfred start --chat` instead, the first time Claude Code asks whether you trust
Alfred's private session folder. Say yes: it is Alfred's own folder, outside this repository.

## 6. Answer the setup questions

Alfred opens its talk drawer and walks you through the setup, one short question at a time:

1. **Connectors.** Which ones to watch and how often. The rest are looked up in for context.
2. **Slack.** Channels to ignore, and channels to read although you are not a member.
3. **Email.** Senders or kinds of mail to ignore.
4. **Hours.** The days and hours Alfred should look.
5. **Your name.** How Alfred addresses you.

Each answer is shown as one exact command, such as `alfred setup ignore slack '#example-random'`.
Type **y** to run it or **n** to decline, then press enter. Alfred never changes your setup
without that **y**.

## 7. Tune your settings

Press **tab** twice for the settings tab (the first press shows the calendar). It lists
everything connected to your account.

![The settings tab: each connection, watched or off, with its lists](screens/settings.png)

- **↑ ↓** pick a line.
- **← →** switch a connection between **watched** (Alfred reads it for what needs you) and
  **off**. Every connection Alfred can look things up in is read for context when an item
  needs it, watched or not.
- **- +** change how often a watched source is checked, from 5 minutes to 8 hours.
- **Enter** (or a click) opens a connection: what always reaches you from it, then its own
  lists, **read in full** (such as Slack channels you are not in) and **ignored**. **a** adds
  an entry, with a note after a colon if you like, and **d** removes the highlighted one.
  Entries an earlier version of Alfred kept under "Watched channels" or "Ignore" in
  preferences.md show there too, marked as from your older list; **d** removes them from it.
  Slack and Gmail both read the older "Ignore" list, so its entries show under both, and **d**
  takes one off for both.
- **Enter** on the looking hours or your name changes them.

The same changes work from a shell:

```sh
alfred setup source slack --mode watched --interval 15
alfred setup source notion --mode off
alfred setup read slack '#example-launch: release talk'
alfred setup ignore gmail 'newsletters'
alfred setup hours --days mon-fri --hours 08:00-18:00
alfred setup show
```

## 8. Tell Alfred about you

```sh
alfred prefs
```

This opens your preferences: who you are, the people who matter, what to ignore and how you
write. Alfred reads them on every check, and its drafts follow your style.

## 9. Try a check

Press **c** in the app to refresh: Alfred reads every watched source again now. Or preview a
check from a shell without saving anything:

```sh
alfred check --dry-run
```

You're set. Keep `alfred start` open in a pane while you work; the [README](../README.md#using-alfred)
shows how to use it.

## Later

- **A new connector.** Connect it in Claude Code, then tell Alfred in talk ("I added Linear").
- **Where your data lives.** `alfred where` prints the folders. Your settings are in
  `~/.config/alfred` and the list in `~/.local/state/alfred`, never in this repository.
- **No full terminal?** `alfred start --chat` runs Alfred in Claude Code's own screen instead.
- **herdr.** See [Alfred in herdr](../README.md#alfred-in-herdr-optional).
