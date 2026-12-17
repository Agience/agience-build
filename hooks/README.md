# Claude Code hooks → Mantle

Hooks that make Mantle Claude Code's context store. Sources live here and are installed into
`~/.claude/hooks/`:

```
python agience-build/scripts/install_agent_env.py            # report drift
python agience-build/scripts/install_agent_env.py --install  # copy into ~/.claude
```

None of them is wired into the user settings: `--install` removes every settings entry that runs a
script from `~/.claude/hooks/` other than those `install_agent_env.WIRED` names, which is none (B-9117).
`archive_transcript.py` keeps its transcript renderer.

`mantle_common.py` holds the shared HTTP and auth code. Every hook is best-effort: when Mantle is down
or refuses, the hook exits 0 with no output.

**Target.** `python ~/.claude/hooks/mantle_target.py [home|dev]` points both the hooks and Claude
Code's own `mcpServers.mantle` at one node (`~/.claude/mantle-target.json`). Switch only through it.

**Credentials.** A static bearer for the target, or an access token minted from the refresh token in
`~/.claude/mantle-refresh-token` (outside every repo).

**Checking.** `/hooks` in a session lists what is registered; `claude --debug` shows a hook's stderr.
A hook can be run by hand by piping its JSON input on stdin.
