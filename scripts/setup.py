r"""One command from a clone of agience-build to a seat that works on Agience as you.

    python agience-build/scripts/setup.py            # set up this machine
    python agience-build/scripts/setup.py --check    # say what is missing; write nothing

Three steps, each skipped when it is already done:

1. The tools a seat needs are on PATH: git, Python 3.11 or newer, and Claude Code (`claude`).
2. The skills and hooks this repo carries are installed into `~/.claude` (install_agent_env).
3. Agience's MCP server is added to Claude Code for this user, as the client Agience's Origin
   registered for Claude Code: a public client with no secret, called back only on this machine.

Then open Claude Code and run `/mcp`: it signs you in to Agience in your browser, as yourself. No
key is copied, minted or stored by this script. Setup prints how long it took and how many steps
it ran.
"""
from __future__ import annotations

import argparse
import pathlib
import shutil
import subprocess
import sys
import time
from typing import Callable, List, Optional, Sequence, Tuple

SERVER = "mantle"
MCP_URL = "https://mantle.agience.ai/mcp"
#: The client Agience's Origin registered for Claude Code: public, no secret.
CLIENT_ID = "dcr_J3EsmYPfAxJARK3rQPnwGmFer5G9FgG8"
#: The only callback that client may use: http://localhost:53134/callback.
CALLBACK_PORT = 53134
MIN_PYTHON = (3, 11)
TOOLS = ("git", "claude")

Run = Callable[[Sequence[str]], Tuple[int, str]]


def run(cmd: Sequence[str]) -> Tuple[int, str]:
    """Run `cmd`, returning its exit code and its output."""
    try:
        p = subprocess.run(list(cmd), capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return p.returncode, (p.stdout or "") + (p.stderr or "")


def mcp_add_command() -> List[str]:
    """The `claude mcp add` line that puts Agience's MCP server in Claude Code for this user."""
    return ["claude", "mcp", "add", "--scope", "user", "--transport", "http", SERVER, MCP_URL,
            "--client-id", CLIENT_ID, "--callback-port", str(CALLBACK_PORT)]


def missing_tools(which: Callable[[str], Optional[str]] = shutil.which,
                  version: Tuple[int, ...] = tuple(sys.version_info[:2])) -> List[str]:
    """What a seat needs and this machine lacks, one line each."""
    out = [f"{t} is not on PATH" for t in TOOLS if not which(t)]
    if version < MIN_PYTHON:
        out.append("Python %s or newer is needed; this is %s" % (
            ".".join(map(str, MIN_PYTHON)), ".".join(map(str, version))))
    return out


def setup(root: pathlib.Path, check: bool, *, run_fn: Run = run,
          which: Callable[[str], Optional[str]] = shutil.which,
          version: Tuple[int, ...] = tuple(sys.version_info[:2]),
          install_fn: Optional[Callable[[pathlib.Path], int]] = None,
          drift_fn: Optional[Callable[[pathlib.Path], int]] = None,
          out: Callable[[str], None] = print, clock: Callable[[], float] = time.monotonic) -> int:
    """Set this machine up (or, with `check`, say what is missing): 0 when it is a working seat."""
    if install_fn is None or drift_fn is None:
        sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
        import install_agent_env as env
        install_fn = install_fn or env.install
        drift_fn = drift_fn or env.check
    t0, steps, failed = clock(), 0, False

    steps += 1
    lacking = missing_tools(which, version)
    for line in lacking:
        out(f"missing: {line}")
    if lacking:
        out("install what is missing, then run setup again")
        return 1
    out("ok: git, Python and Claude Code")

    steps += 1
    if check:
        if drift_fn(root):
            out("to do: skills and hooks differ from this repo's")
            failed = True
        else:
            out("ok: skills and hooks match this repo's")
    elif install_fn(root):
        out("failed: skills and hooks were not installed")
        return 1
    else:
        out("ok: skills and hooks installed")

    steps += 1
    code, _ = run_fn(["claude", "mcp", "get", SERVER])
    if code == 0:
        out(f"ok: Claude Code has the {SERVER} MCP server")
    elif check:
        out(f"to do: add the {SERVER} MCP server: " + " ".join(mcp_add_command()))
        failed = True
    else:
        code, said = run_fn(mcp_add_command())
        if code:
            out(f"failed: claude mcp add: {said.strip()}")
            return 1
        out(f"ok: {SERVER} MCP server added for this user")

    out("setup %s in %.1f s, %d steps" % ("checked" if check else "ran", clock() - t0, steps))
    if not check:
        out("next: open Claude Code and run /mcp, then sign in to Agience in your browser")
    return 1 if failed else 0


def main() -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true", help="say what is missing; write nothing")
    args = ap.parse_args()
    return setup(pathlib.Path(__file__).resolve().parents[1], args.check)


if __name__ == "__main__":
    sys.exit(main())
