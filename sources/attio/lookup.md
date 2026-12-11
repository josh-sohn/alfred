# Attio: looking something up

Use what `context.json` lists for `attio` under `lookups`: its tools, or its `command`.

- A company, person or deal named in an item: search the records for its name (or an email
  address or web domain), limited to the objects that fit (`companies`, `people`, `deals`),
  and use a record only when one result clearly is the one named.
- A link to an Attio record: the object and record id are in its path; get that record by id.
- Use what the record shows, such as its owner, stage and value, to judge how much the item
  matters and what the reply should say.

## Through a command

When `attio` has a `command`, a local reader stands in for the tools, and these are the
subcommands it is expected to offer (run only those listed in its `subcommands`):

- `search '<text>'`: people, companies and deals whose name, email address or domain matches.
- `record <object> <record id>`: one record, with its main values. `<object>` is `people`,
  `companies` or `deals`, as `search` shows it.
- `notes <object> <record id>`: the notes on that record, newest first.
