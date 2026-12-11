"""Alfred's terminal app (`alfred start`): the checklist always on screen, one item at a time
beside it, and the session behind it to talk to.

The core knows nothing of the terminal:
  conversation.py  the session as a child process, its replies as events
  watching.py      the watcher's looks, in a thread of the app
  actions.py       what a keypress does: every write happens here, in Alfred's own code
  model.py         what the screen shows, from Alfred's validated list and settings
The views only draw and take keys:
  canvas.py, theme.py, views.py   pure functions from the app's state to a grid of cells
  app.py                          the app's state, and what each key and event changes
  terminal.py                     curses: draws the grid, reads keys, follows resizes
"""
