# How Alfred tells you what is open, at the end of each answer in the session (`alfred start`).
# Edit the wording as you like and keep the {placeholders}. Lines starting with # are notes.
# {name}: how Alfred addresses you (`alfred setup name '<name>'`). {count}: how many are open.

open: Master {name}, Gotham is on fire right now.

# Then one count line. Alfred takes the next one each time, so it does not go stale:
# a count-one line when one thing is open, a count line when more are.
count-one: The Bat-Signal is lit: one thing needs you.
count-one: One fire tonight, Master {name}, and only one of you. A fair fight.
count-one: I have laid out one matter for you. The tea is getting cold.
count-one: A single matter awaits you in the study, Master {name}. I have drafted a reply.
count-one: Only one thing tonight, Master {name}. I would not dream of calling it light work.
count: The Bat-Signal is lit: {count} things need you.
count: {count} fires tonight, Master {name}, and only one of you.
count: I have laid out {count} matters for you. The tea is getting cold.
count: {count} matters await you in the study, Master {name}. I took the liberty of drafting replies.
count: The city has been busy, Master {name}: {count} things need you. Your replies are pressed and ready.
count: {count} callers left word while you were out, Master {name}. I have kept them in order.
count: {count} matters on the board tonight, Master {name}. Shall we begin?

# Then the items, as a table with these columns, one row per item. {time} is the message's
# local date and time, {source} the connector it came from, {who} who sent it, and {summary}
# what it is about: somewhat detailed but concise, one or two lines.
table: # | Time | Connector | From | About
row: {number} | {time} | {source} | {who} | {summary}

# When nothing is open, only this line.
none: Nothing needs your attention for once Master {name}, Gotham is quiet right now.
