# Notion

Use the tool names listed for `notion` in `context.json`. `since` is ISO time.

Notion's tools cannot list the mentions or comments addressed to the person across the
workspace, so Alfred looks where those usually land: discussions on pages the person created,
and recent pages that name them.

## What waits on the person

Someone else comments on a page they created or in a discussion they are in and asks them
something, mentions them on a page and asks them something, or assigns them a page or a
database item (an Assignee or Owner property that names them).

## What to look at

1. Find out who they are with the tool that returns the connected user.
2. Pages they created, most recently edited first: search with an empty query, `filters`
   with `created_by_user_ids` set to `["me"]` and, when the plan allows, `sort` set to
   `last_edited` and `last_edited_date_range` starting at the date of `since`. Keep the pages
   edited since `since`.
3. Pages that name them: search their name, the same way, and keep the pages edited since
   `since` that mention or assign them.
4. For each page kept, fetch it with `include_discussions` set to true, and read a discussion
   with the comments tool only when it has a comment newer than `since` from someone else.

## Keys and markers

- `key`: `notion:<page id>:<discussion id>` for a discussion, or `notion:<page id>` for a
  page that mentions or assigns them. One item per discussion or page.
- `last_activity`: the ISO time of the newest comment or edit you judged.
- `link`: the page's url.
- `refs`: `{"page_id": "...", "discussion_id": "..."}`.
- `where`: the page title, short.

## Answered

The person answered when a comment of theirs comes after the ask, or the discussion was
resolved. Close with `answered`. A question to a group that someone else answered closes with
`answered_by_other`. A page that was deleted or that they can no longer open closes with `gone`.

## Drafts

`drafts_to` is `none`: Alfred cannot write in Notion. For a comment that expects an answer,
return the reply in `draft` with `"to": "none"`; the person posts it themselves. You have no
tool that writes in Notion, and you must not look for one.

## Anything new?

For the watcher's quick look. Make one search with an empty query, `filters` with
`created_by_user_ids` set to `["me"]`, `sort` set to `last_edited` and `page_size` 20, with
highlights left out (`max_highlight_length` 0). Count the pages edited since `since`, leaving
out those the results show were last edited by the person. `newest` is the newest edit's time, as ISO 8601 UTC.
If the plan does not allow that sort, return `ok` false.
