# Attio

Use the tool names listed for `attio` in `context.json`. `since` is ISO time; Attio's times are
ISO too.

## What waits on the person

A task assigned to them that is not done: new, due today, or overdue. Attio's tools cannot
list comments that mention them across the workspace, so comments count only on the record a
task of theirs links to.

## What to look at

1. Find their workspace member id with the tool that returns the current user.
2. Their open tasks: list tasks assigned to that id with `is_completed` false, sorted by
   deadline. A task created since `since`, or due today or earlier, may need them.
3. Look up a task's linked record, and its comments, only when you need them to say what the
   task is about or what is asked.

## Keys and markers

- `key`: `attio:<task id>`. One item per task.
- `last_activity`: the task's creation time, as ISO time; when it falls due, its deadline.
- `link`: the task's or the linked record's url, if the tools give one.
- `refs`: `{"task_id": "...", "record_id": "<the linked record, if any>"}`.
- `where`: the linked record's name, short.

## Answered

A task that is completed or assigned to someone else closes with `answered`. A task that was
deleted closes with `gone`.

## Drafts

`drafts_to` is `none`: Alfred cannot write in Attio. Return no draft unless the task asks for a
reply the person will send elsewhere; then return it in `draft` with `"to": "none"`. You have no
tool that changes a record or a task, and you must not look for one.

## Anything new?

For the watcher's quick look. Find their workspace member id, then list their tasks once with
`is_completed` false and `created_at_gte` set to `since`. Count the tasks someone else created.
`newest` is the newest task's creation time, as ISO 8601 UTC.
