# Drive

Use the tool names listed for `drive` in `context.json`. `since` is ISO time; Drive's queries
take it as written, in single quotes.

This source also covers comments on Google Docs, Sheets and Slides: Drive shows them as the
file's follow-ups.

## What waits on the person

A comment assigned to them or that mentions them, a suggestion on a file of theirs (Drive calls
these the file's follow-ups), or a file someone newly shared with them that asks something of
them.

## What to look at

1. Files with follow-ups for them: search `followUp = 'any' and modifiedTime > '<since>'`,
   with `includeRichMetadata` set to true and `excludeContentSnippets` set to true.
2. Files shared with them: search `sharedWithMe = true and modifiedTime > '<since>'`, ordered
   by `modifiedTime desc`, the same way. A file shared only so they can read it, with no ask,
   is `fyi` at most.
3. Read a file with its comments (`includeComments` set to true) only when its last comment is
   newer than `since`, to find the ask. Do not read whole files otherwise.

## Keys and markers

- `key`: `drive:<file id>`. One item per file.
- `last_activity`: the file's `last_commented_time`, or its modified time when no comment
  applies, as ISO time.
- `link`: the file's url.
- `refs`: `{"file_id": "..."}`.
- `where`: the file's title, short.

## Answered

The person answered when they replied after the ask, the comment was resolved, or the file no
longer has a follow-up for them. Close with `answered`. A file that was trashed or that they can
no longer open closes with `gone`.

## Drafts

`drafts_to` is `none`: Alfred cannot comment in Drive. For a comment that expects an answer,
return the reply in `draft` with `"to": "none"`; the person posts it themselves. You have no
tool that changes, comments on or shares a file, and you must not look for one.

## Anything new?

For the watcher's quick look. Make one search:
`(followUp = 'any' or sharedWithMe = true) and modifiedTime > '<since>'`, with
`excludeContentSnippets` set to true, `includeRichMetadata` set to true and `pageSize` 20.
Count the files last modified or commented on by someone else since `since`. `newest` is the
newest of those times, as ISO 8601 UTC.
