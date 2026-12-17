# agience-build

[![License](https://img.shields.io/badge/license-Apache--2.0-blue)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](scripts/)
[![Sponsor](https://img.shields.io/badge/Sponsor-Agience-EA4AAA?logo=githubsponsors&logoColor=white)](https://github.com/sponsors/Agience)

**The agent tooling for a multi-repo workspace.** The skills and hooks that assistants read, the
scripts that install them, and the editor views onto the whole tree.

The repos are **siblings** of this one under a shared parent. That parent holds repos and is not
itself a repo, so the tooling that describes the workspace lives here instead — in a repo that is
pushed, so the workspace carries what restores its own configuration.

## Set up a seat

One command takes a clone to a seat that works on Agience as you:

```bash
python scripts/setup.py          # set up this machine
python scripts/setup.py --check  # say what is missing, changing nothing
```

It checks for git, Python 3.11 or newer and Claude Code, installs the skills and hooks below, and adds
Agience's MCP server to Claude Code for your user. Then open Claude Code and run `/mcp`: it signs you
in to Agience in your browser, as yourself. No key is copied or stored.

## Install the agent environment

`skills/` and `hooks/` are the **source**. They run from `~/.claude/`, which no repo tracks, so a
copy that runs is recoverable from nowhere unless it is installed from one that is.

```bash
python scripts/install_agent_env.py            # what would change, changing nothing
python scripts/install_agent_env.py --install  # copy skills and hooks out to ~/.claude/
python scripts/install_agent_env.py --adopt    # bring an edit made at the destination back here
```

Edit them here and install outward. An edit made at the destination is lost on the next install, and
`--adopt` is how one is brought back.

**The skills carry no scripts and name no paths.** Each one states the invariant and how to discover
the tree on the day it runs; the sweeps are composed per run. A measurement that earns permanence
becomes a gate with a paired test, not a scanner a skill calls.

## Skills

| skill | what it decides |
|---|---|
| [`doc-triage`](skills/doc-triage/SKILL.md) | **where** a document lives — promoted to the corpus, parked in `_scratch/CURRENT` as live work, or set down in `_archive`. This is the working-floor cleanup pass. Placement only; it rewrites no prose |
| [`doc-current-state`](skills/doc-current-state/SKILL.md) | **how** a document reads — state what is true now, drop the change history. Prose only; it changes no code |
| [`doc-sweep`](skills/doc-sweep/SKILL.md) | the same current-state pass at workspace scale: rank the tree, cut the list, hand out one file at a time behind a code-digest gate |

## Hooks — the memory lane

[`hooks/`](hooks/) carries prose and transcripts into a running store and reads context back before a
prompt. Every hook imports `mantle_common`, which is why a missing setting there is reported rather
than raised: a raise would take the whole capture layer down over a value most hooks never read.

No hook is wired into the user settings (`install_agent_env.py`'s `WIRED` is empty, B-9117): the
user-level lane wrote on every turn of every session and nothing read it back.

| script | what it does |
|---|---|
| [`capture_commits.py`](hooks/capture_commits.py) | stores a commit as an artifact |
| [`archive_transcript.py`](hooks/archive_transcript.py) | renders a session transcript into one artifact per session |
| [`mantle_target.py`](hooks/mantle_target.py) | points the scripts and the agent's `mcpServers.mantle` at one node |

**The workspace location is configuration, never a guess.** Set it once with
`python ~/.claude/hooks/mantle_target.py --repos-root <path>`, or export `AGIENCE_REPOS` for a
one-off. There is no discovery fallback: walking up for a marker file either finds nothing, or finds
a lookalike and addresses the wrong tree.

## Scripts

All report by default; writing takes a flag.

| script | what it does | flags |
|---|---|---|
| [`setup.py`](scripts/setup.py) | one command from a clone to a working seat: checks the tools, installs the skills and hooks, adds Agience's MCP server to Claude Code | `--check` |
| [`install_agent_env.py`](scripts/install_agent_env.py) | copies [`skills/`](skills/) and [`hooks/`](hooks/) out to `~/.claude/` | `--install` · `--adopt` · `--force` |
| [`fleet_guard.py`](scripts/fleet_guard.py) | the three ways concurrent agents corrupt a shared checkout, made hard to do by accident | `status` · `preflight <repo>` · `release` |
| [`mcp_config.py`](scripts/mcp_config.py) | writes `.vscode/mcp.json` into each repo. The bearer token is a VS Code `${input:}` and is never written to disk | `--write` · `--check` |
| [`doc_sweep.py`](scripts/doc_sweep.py) | standalone bulk de-shouting: safe deletions applied, everything else flagged for a person. No skill depends on it | `--write` · `--flags` · `--worklist` |

## Release tooling

[`release/platform_release/`](release/platform_release/) is the generic core of a platform release
pipeline: moving the pipeline's state folder, its lock files and the wait a local suite takes while
an acceptance run holds the test node, a process environment with no real mail sender, the release
commit messages, package versions, read-only git queries with bounded calls, changelog entries and
the public-text scan. It names no deployment's hosts or settings; a deployment states them once
with `deployment.configure`. Its tests are in [`release/tests/`](release/tests/).

A deployment pins one release by version and commit, checks out that commit and imports the package
as `platform_release`. `platform_release.__version__` is the release, and the pin must match it.
Each release is a `v<version>` tag and a [changelog](CHANGELOG.md) entry.

### Working alongside other agents

Several agents share one checkout. Nothing serialises them, so the tree a command reads is not
necessarily the one it was reasoning about a minute ago.

```bash
python scripts/fleet_guard.py status            # every repo: dirty, staged, remote drift
python scripts/fleet_guard.py preflight <repo>  # is it safe to commit or push here now?
```

`preflight` refuses to call a tree safe while anything is uncommitted, and prints the exact
`--force-with-lease` spec for the sha it just observed. **Stage the paths you changed by name.**
`git add -A` takes whatever is in the tree, including another agent's half-finished edit, and the
commit then lands under a message that does not describe it.

## The views

Three editor workspaces, one per role. Each is a window onto the same disk and copies nothing.

| view | for |
|---|---|
| [`vscode/agience.code-workspace`](vscode/agience.code-workspace) | platform developer / architect — the services and the canon behind them |
| [`vscode/mantle.code-workspace`](vscode/mantle.code-workspace) | the lattice slice |

They open the workspace **root** as their first folder, so their paths are relative to
[`vscode/`](vscode/) and read `../..` outward. Adding a repo means adding a folder entry; nothing
else registers it.

The views are windows, not a registry — a repo appears in one because it is on disk, not because the
view enrols it.

## Conventions

- `node.env` is committed and carries no credential; `.env` beside it is ignored. That split is what
  makes configuration reviewable.
- A `_`-prefixed directory is a working tree rather than a product, and is not published.
- Line endings are load-bearing: [`.gitattributes`](.gitattributes) normalises to LF in the
  repository, because a shell script with CRLF fails inside a container with an error that names the
  interpreter rather than the line endings.

Licensed under Apache-2.0 — see [`LICENSE`](LICENSE) and [`NOTICE`](NOTICE). Contributions:
[`CONTRIBUTING.md`](CONTRIBUTING.md).

## Declaration of generative AI use

The author used Anthropic's Claude Opus (versions 4.8, 5, and 5.5) in the preparation of this work. Its
contribution was to write code, and to generate and validate content. The ideas, the construction
and the claims are the author's. No other generative AI tool was used. The author reviewed and
edited all output and takes full responsibility for the content of this publication.
