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
                             the interactive session the person starts with `alfred start`
  match_tool(name, bare, hint) -> bool      does a harness tool name stand for this bare tool
  is_connection_tool(name) -> bool          is it an MCP (connection) tool
  READ_TOOL, WRITE_TOOL                     the harness's built-in file tools
  FAST_MODEL                                the model for the watcher's quick looks
  SHELL_TOOL                                the tool that runs a command, which the session may
                                            use only for `alfred setup`, after the person's yes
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
