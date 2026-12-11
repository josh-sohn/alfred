# Notion: looking something up

Use the tool names listed for `notion` under `lookups` in `context.json`.

- A link to a Notion page or database: fetch it by its url. Fetch only the page named, not
  the pages it links to, unless the item is about one of them.
- A page or project named by its title: search the title, with `page_size` 5 and highlights
  left out (`max_highlight_length` 0), and fetch a page only when one result clearly is the
  one named.
- A person named in an item: the users tool says who they are in the workspace.
- A page you cannot open (no access, deleted) is not an error of the item: go on without it.
