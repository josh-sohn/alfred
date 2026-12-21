# Linear

Use the tool names listed for `linear` in `context.json`. `since` is ISO time; Linear's times
are ISO too.

## What waits on the person

Someone else mentions them in an issue or a comment, assigns them an issue, asks them to review
or decide something, or asks them something in a comment on an issue they created, are
assigned or follow.

## What to look at

1. Their inbox: read notifications, newest first, until they are older than `since`. Each
   names the issue and what happened: a mention, an assignment, a comment, a status change.
2. Issues assigned to them that changed since `since` (assignee `me`, `updatedAt` set to
   `since`), for an ask the inbox did not show.
3. For each team or project under "Linear: read in full" in `PREFERENCES.md`, the issues in it
   that changed since `since` (that team or project, `updatedAt` set to `since`); judge them
   as issues the person follows.
4. Open an issue and its comments only when a notification or change suggests it may need
   them. Skip status changes, their own actions, updates from bots and integrations, and the
   teams, projects and kinds of update under "Linear: ignore" in `PREFERENCES.md`, unless
   `PREFERENCES.md` says otherwise.

## Keys and markers

- `key`: `linear:<issue identifier>`, for example `linear:ENG-0000`. One item per issue.
- `last_activity`: the ISO time of the newest comment or change you judged.
- `link`: the issue's url.
- `refs`: `{"issue": "<identifier>", "comment_id": "<the comment that asks, if any>"}`.
- `where`: the issue identifier and its team or project, short.

## Answered

The person answered when a comment of theirs comes after the ask, or the issue was moved to
done or canceled, or was assigned to someone else. Close with `answered`. A question to a group
that someone else answered closes with `answered_by_other`. An issue that was deleted or
archived closes with `gone`.

## Drafts

`drafts_to` is `none`: Alfred cannot post in Linear. For a comment that expects an answer,
return the reply in `draft` with `"to": "none"`; the person posts it themselves. You have no
tool that writes in Linear, and you must not look for one.

## Dates

The due dates of the issues assigned to the person: list the issues assigned to them (assignee
`me`) that are not done or canceled and have a due date, once per check. Each is a date with
`key` `linear:<issue identifier>:due`, `at` its due date, `title` what is due, `from` its team
or project and `link` the issue's url. A `linear:` due date in `dates.json` whose issue is not
in that list any more goes in `dates_gone`.

## Anything new?

For the watcher's quick look. Read the first page of notifications with `limit` 20. Count
those newer than `since` that come from someone else. `newest` is the newest one's time, as ISO 8601 UTC.
