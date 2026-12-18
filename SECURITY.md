# Security

Alfred reads messages that other people wrote and gives them to a model, so a message can try
to steer that model. Alfred's answer is structural: neither a check nor the session you talk to
has a tool that sends anything, and in Alfred's app (`alfred start`) neither can write anywhere
but its own folder.

In the app, apart from an orchestrator you set up (below), three things write outside Alfred's own
files, and each happens only on your keypress, in Alfred's own code:

- **Sending a chat reply** ("Send on behalf of you"). A separate session starts for that one
  message, with the send tool and the two tools that re-read the conversation and nothing else
  that writes. A guard blocks the call unless its conversation, thread and text are exactly
  what you saw, and blocks any second send. Alfred re-reads the conversation first and does not
  send if someone wrote since. If the stored draft or where it goes changed while you were
  reading, nothing is sent and the new text is shown to you again. The record that it may have
  been sent is written before the send and settled from the tool log afterwards.
- **Creating a mail draft** ("Create the draft for you"). A session that may make exactly one
  call, the mailbox's create-draft call, with exactly the recipients, subject and text on
  screen and the message the item answers; the guard blocks anything else. No check ever
  creates a draft. The draft waits in your mailbox. Alfred never sends mail. "Change the
  message" on a reply not in your mailbox yet writes nothing there. On a draft already there it
  updates it when it is still exactly as Alfred wrote it, and otherwise writes a new one beside
  it.
- **Changing the setup**. The session you talk to can only propose a change, in a file in its
  folder. The app shows it as the exact `alfred setup ...` command and runs it only when you
  type y and press enter; the command takes plain words only. A key in the settings tab runs one
  `alfred setup` command of its own, for the line you highlighted (a source's mode or interval,
  an entry of one of its lists, the hours or your name), and shows the command it ran. Neither
  can set the command a source is read through: only you can, by editing `config.ini`.

If you set an orchestrator in `config.ini` (none is set by default), Alfred also sends it
questions by itself, with no keypress. Each carries the question in Alfred's own words and the
item's source and link, and the message's excerpt only if you turn `include_text` on.

The session you talk to has no send tool, no draft tool and no setup or send command: the agent
CLI runs with no permission prompt, the guard allows only reading its own folder, writing its
`out/` folder, the read tools of your watched sources and the lookup tools of the others, and
the read-only lookup commands you named yourself in `config.ini`, each with the subcommands you
listed and plain arguments, none of them an option. Nothing it reads can add a tool or a
command. Talking about an item adds nothing to that: Alfred answers with what those tools read, and a
new draft it writes is a result like any other, shown to you before you choose anything. Its
results are files Alfred validates before using; the list on screen is drawn from
Alfred's own validated list, never from the model's words, and every piece of text from a
message is stripped of control characters before it reaches your terminal, so a message cannot
move the cursor, recolour or retitle it.

Inside herdr, Alfred reports its state on its own pane and shows herdr's toasts. It never
changes herdr's settings, theme, keys or plugins and never touches another pane or tab.

The chat (`alfred start --chat`) runs Alfred in your agent CLI's own screen instead. There the
session can run `alfred setup`, with plain arguments, and `alfred send <item> --text '<the
reply>'`, and create a mail draft, each only after you approve that exact call in your agent
CLI's permission prompt; the guard asks for that prompt every time, whatever permission mode the
CLI runs in, auto mode included. `alfred send` sends only if the text equals the item's stored
draft, through the same guarded send session, once.

If you find a way around any of that, or any way Alfred could leak or send data you did not
approve, please report it privately through GitHub's "Report a vulnerability" button on this
repository's Security tab rather than in a public issue. Do not include real message content in
the report; a synthetic example is enough.
