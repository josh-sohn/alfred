# Jira

Use the tool names listed for `jira` in `context.json`. `since` is ISO time; write it in JQL as
`"YYYY-MM-DD HH:mm"`. Every search and read needs the site's `cloudId`: find it once with the
accessible-resources tool, and the person's account id with the user-info tool.

## What waits on the person

Someone else mentions them in an issue or a comment, assigns them an issue, asks them to review
or decide something, or asks them something in a comment on an issue they reported, are
assigned or watch.

## What to look at

1. Issues that changed since `since` and involve them: search with the JQL
   `updated >= "<since>" AND (assignee = currentUser() OR reporter = currentUser() OR watcher = currentUser())`,
   newest first.
2. Mentions of them: search with `updated >= "<since>" AND comment ~ "<their account id>"`.
3. The projects and boards under "Jira: read in full" in `PREFERENCES.md`: search with
   `updated >= "<since>" AND project = <key>`, and judge them as a channel the person reads.
4. Open an issue and its comments only when a result suggests it may need them. Skip status
   changes, their own actions, updates from bots and automation rules, and anything under
   "Jira: ignore" in `PREFERENCES.md`.

## Keys and markers

- `key`: `jira:<issue key>`, for example `jira:ENG-0000`. One item per issue.
- `last_activity`: the ISO time of the newest comment or change you judged.
- `link`: the issue's browse url.
- `refs`: `{"issue": "<issue key>", "comment_id": "<the comment that asks, if any>"}`.
- `where`: the issue key and its project, short.

## Answered

The person answered when a comment of theirs comes after the ask, or the issue was resolved or
assigned to someone else. Close with `answered`. A question to a group that someone else
answered closes with `answered_by_other`. An issue that was deleted or that they can no longer
see closes with `gone`.

## Drafts

`drafts_to` is `none`: Alfred cannot post in Jira. For a comment that expects an answer, return
the reply in `draft` with `"to": "none"`; the person posts it themselves. You have no tool that
writes in Jira, and you must not look for one.

## Dates

The due dates of the issues assigned to the person: search once per check with
`assignee = currentUser() AND resolution = Unresolved AND duedate >= startOfDay()`. Each is a
date with `key` `jira:<issue key>:due`, `at` its due date, `title` what is due, `from` its
project and `link` the issue's browse url. A `jira:` due date in `dates.json` whose issue is not
in that search any more goes in `dates_gone`.

## Anything new?

For the watcher's quick look. Make search 1 of "What to look at" with `maxResults` 20, asking
only for the `updated` field. Count the issues updated after `since`. `newest` is the newest
one's time, as ISO 8601 UTC.
