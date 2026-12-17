"""setup.py takes a clone to a working seat in one command: it refuses a machine that lacks a tool,
installs the skills and hooks, and adds Agience's MCP server once; --check writes nothing."""
from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import setup as S  # noqa: E402


def _machine(has_server=False, tools=("git", "claude"), version=(3, 12)):
    calls, said = [], []

    def run_fn(cmd):
        calls.append(list(cmd))
        if cmd[:3] == ["claude", "mcp", "get"]:
            return (0, "") if has_server else (1, "not found")
        return 0, ""

    installs = []
    kw = dict(run_fn=run_fn, which=lambda t: f"/bin/{t}" if t in tools else None, version=version,
              install_fn=lambda root: installs.append(root) or 0, drift_fn=lambda root: 1,
              out=said.append, clock=lambda: 0.0)
    return calls, said, installs, kw


def test_setup_installs_the_skills_and_adds_the_mcp_server_as_the_registered_client():
    calls, said, installs, kw = _machine()
    assert S.setup(pathlib.Path("."), False, **kw) == 0
    assert installs and S.mcp_add_command() in calls
    add = S.mcp_add_command()
    assert add[add.index("--client-id") + 1] == S.CLIENT_ID and add[add.index("--callback-port") + 1] == "53134"
    assert "--scope" in add and add[add.index("--scope") + 1] == "user"
    assert any(x.startswith("next: open Claude Code and run /mcp") for x in said)
    assert any(x.startswith("setup ran in") and x.endswith("3 steps") for x in said)


def test_a_server_already_added_is_left_as_it_is():
    calls, _, _, kw = _machine(has_server=True)
    assert S.setup(pathlib.Path("."), False, **kw) == 0
    assert S.mcp_add_command() not in calls


def test_check_writes_nothing_and_names_what_is_left_to_do():
    calls, said, installs, kw = _machine()
    assert S.setup(pathlib.Path("."), True, **kw) == 1
    assert not installs and S.mcp_add_command() not in calls
    assert any(x.startswith("to do: add the mantle MCP server: claude mcp add") for x in said)


def test_a_machine_without_claude_code_or_a_new_enough_python_is_refused_before_anything_is_written():
    calls, said, installs, kw = _machine(tools=("git",), version=(3, 9))
    assert S.setup(pathlib.Path("."), False, **kw) == 1
    assert not installs and not calls
    assert "missing: claude is not on PATH" in said
    assert any(x.startswith("missing: Python 3.11 or newer is needed") for x in said)
