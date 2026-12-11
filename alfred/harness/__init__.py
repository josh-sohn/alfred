"""Harness adapters: how each agent CLI is started unattended and how its tools are named.

An adapter module provides:
  NAME                       the name used in config.ini
  available() -> str | None  why it cannot run, or None when it can
  run(run_dir, prompt, allow, deny, guard_rules, schema, model, timeout, tools, cancel) -> Outcome
                             on any stop (timeout, cancel, interrupt, even a repeated one) it
                             kills and reaps the session before returning or raising, so
                             send.settle reads a final guard.log
  list_tools(run_dir, timeout) -> Outcome   (Outcome.init_tools holds every tool it can see)
  session_settings(rules_path, hooks) -> str
                             the guard and Alfred's session hooks, in the CLI's settings format
  session_command(prompt, allow, deny, settings, system_prompt, session_id, resume, model)
                             the interactive chat session (`alfred start --chat`)
  app_command(allow, deny, settings, system_prompt, session_id, resume, model, tools)
                             the session behind the app, reading messages on stdin
  user_message(text) -> str  one message to that session, as a line of its input
  app_events(line) -> list   what one line of that session's output means to the app:
                             ("text", str) as it is written, ("said", str) from an Alfred hook,
                             ("tool", name) as a call starts, ("turn_end", (ok, text))
  match_tool(name, bare, hint) -> bool      does a harness tool name stand for this bare tool
  is_connection_tool(name) -> bool          is it an MCP (connection) tool
  READ_TOOL, WRITE_TOOL                     the harness's built-in file tools
  FAST_MODEL                                the model for the watcher's quick looks
  SHELL_TOOL                                the tool that runs a command: in the chat, only
                                            `alfred setup` and `alfred send`, after the person's
                                            yes; anywhere, the lookup commands they named
A new adapter is also added to HARNESSES and get() below.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class ToolCall:
    name: str
    input: dict
    ok: bool = False
    result: str = ""


@dataclass
class Outcome:
    ok: bool
    error: str = ""
    text: str = ""
    structured: object = None
    tool_calls: list = field(default_factory=list)
    init_tools: list = field(default_factory=list)
    servers: list = field(default_factory=list)
    denials: list = field(default_factory=list)
    cost_usd: float = 0.0


class HarnessError(Exception):
    pass


HARNESSES = ("claude",)


def get(name):
    if name == "claude":
        from alfred.harness import claude

        return claude
    raise HarnessError(
        "harness %r is not supported yet; this version supports: %s" % (name, ", ".join(HARNESSES))
    )
