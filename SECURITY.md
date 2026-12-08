# Security

Alfred reads messages that other people wrote and gives them to a model, so a message can try
to steer that model. Alfred's answer is structural: a check has no tool that sends anything,
can only read files in its own run folder, and returns a result that Alfred validates before
using. Sending happens only in a separate session that you start with a keypress, for one
message, and a guard blocks the call unless it matches the text and destination you approved.

If you find a way around any of that, or any way Alfred could leak or send data you did not
approve, please report it privately through GitHub's "Report a vulnerability" button on this
repository's Security tab rather than in a public issue. Do not include real message content in
the report; a synthetic example is enough.
