# Drive: looking something up

Use the tool names listed for `drive` under `lookups` in `context.json`.

- A link to a Google Doc, Sheet, Slides or other Drive file: the file id is the part after
  `/d/` (or `id=`). Get the file's metadata first; read its content only when you need it to
  judge the item or write its draft, and then with `includeComments` set to false unless the
  item is about a comment.
- A document named by its title: search `name contains '<a few words of the title>'` with
  `excludeContentSnippets` set to true and `pageSize` 5, and use a file only when one result
  clearly is the one named.
- A file you cannot open (no access, deleted) is not an error of the item: go on without it.
