# Security

Alfred reads messages that other people wrote and gives them to a model, so a message can try
to steer that model. Alfred's answer is structural: neither a check nor the session you talk
to has a tool that sends anything. The session can run `alfred setup`, with plain arguments,
and only after you approve that exact command in your agent CLI's permission prompt; the guard
asks for that prompt every time, whatever permission mode the CLI runs in. Besides that, a check
and the session can run only the read-only lookup commands you named yourself in `config.ini`,
each with the subcommands you listed and plain arguments, none of them an option; nothing they
read can add one. Each can read only files in its own folder and returns a result that Alfred
validates before using.

Sending happens only in a separate session, for one message, and a guard blocks the call unless
it matches the text and destination you approved. That session starts in one of two ways: from
a keypress in `alfred review`, or when the session you talk to runs `alfred send <item> --text
'<the reply>'`, a command whose arguments carry the item and the exact text. The guard makes
your agent CLI ask you to approve that command in every permission mode, auto mode included, so
you approve the exact text you can read in the prompt; it allows the text only as one quoted
argument, so nothing else can run with it. The command sends only if the text equals the item's
stored draft, through that same guarded send session, once, with the record that it may have
been sent written before the send and settled from the tool log afterwards. Nothing else in the
session can send. Mail is never sent: a mail reply becomes a draft in your mailbox, and in the
session only after you approve that write.

If you find a way around any of that, or any way Alfred could leak or send data you did not
approve, please report it privately through GitHub's "Report a vulnerability" button on this
repository's Security tab rather than in a public issue. Do not include real message content in
the report; a synthetic example is enough.
