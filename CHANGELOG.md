# Changelog

All notable changes to `agience-build` are recorded here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

## [2026.12.1] - 2026-12-17

### Added

- `scripts/setup.py`: one command from a clone to a working seat. It checks git, Python and Claude Code, installs the skills and hooks, and adds Agience's MCP server to Claude Code as its registered client; `--check` writes nothing. The README's "Set up a seat" section names it.
- `platform_manifest`: a deployment's platform manifest (repositories, services, workspace), loaded from the path the deployment gives and refused when incomplete or self-contradicting. `Repo.root` takes the workspace. `Manifest.holding` never holds the deployment's `record_repo`.
- `release_gate`: `suites_for` names the suites a shipping repository reaches in the table the deployment gives; `gate_step` runs the gate with the deployment's own public scan and settings check, the version check, and a HEAD that moved failing it.
- `Deployment.record_repo`: the repository holding the release record.

### Changed

- `public_text`: every match of a rule in a file is a hit, and each names its line and the columns of the match (`path:line: label (columns A-B)`), never the matched text.
- `changelog.stamp`: a stamped version lists one heading per kind.
- Hooks: the store hooks return at once and a detached copy makes the write, so a `Stop` hook never makes `claude -p` exit 1. Recall goes through Mantle's search tool, with a fallback for an older node.
- `scripts/install_agent_env.py --install` mirrors the hooks and unwires every settings hook it does not name.

### Removed

- The user-level Mantle store lane: `hooks/recall_context.py`, `hooks/store_file.py`, `hooks/mantle_hook_health.py` and `scripts/import_workspace_to_mantle.py`.
- The `tighten` skill. `skills/` carries the three document skills.

## [2026.11.6] - 2026-11-30

### Changed

- `gitrepo`: a fetch from a remote in `fetch_limits` is cut as stalled before its first object only past `NEGOTIATE_S` (120 s), or its own limit when that is longer, and on its own limit once objects arrive. A share negotiates a fetch with nothing new for about 30 s without receiving anything. `run_bounded` takes `first`, the limit before progress first changes; `Stalled` carries the limit that held, and `run_git` names it.

## [2026.11.5] - 2026-11-30

### Changed

- `gitrepo`: a fetch from a remote the deployment names in `fetch_limits` is cut only when it receives nothing for that limit (`Stalled`), never while objects still arrive, and in all at `GIT_TIMEOUT_S`. `bounded` makes one try of a git call with its limit; `receiving` reads what a fetch has received so far from the repository's object store; `run_bounded` takes a `progress` callable and a `cap`. A fetch cut on a stall is named as having received nothing for its limit.

## [2026.11.4] - 2026-11-30

### Added

- `release/platform_release/command.py`: the release command shell. `utf8_streams` makes the console
  UTF-8 and line-buffered. `run_steps` runs a deployment's (name, step) table against a release
  state: it skips each step the state records as done, writes each step's time to its record, stops
  at the first failure after an `on_failure` hook, and `stop_before` ends a run before a named step.
  `main` parses a deployment's command table, builds its context and turns its named errors into
  `error: ...` and exit 1. `not_yet` is the command for a step no phase has built.

## [2026.11.3] - 2026-11-30

### Changed

- `gitrepo.run_git`: a read (ls-remote or fetch) from a remote the deployment names in `fetch_limits` is tried `SHARED_TRIES` times, waiting `SHARED_BACKOFF_S` between, on a timeout or a failed exit, and its last answer is returned; a read from any other remote that times out is tried once more.

## [2026.11.2] - 2026-11-29

### Added

- `release/platform_release/versions.py`: semantic versions, the next version from the last tag, a change and a breaking change, and each package's version of record checked against every file that declares it and rewritten with its line endings and byte-order mark kept.
- `release/platform_release/gitrepo.py`: read-only git queries for one repository (changes, head, branch, the last version tag, change since a ref, remote heads) and the bounded runner every release git call goes through; a remote read with no answer is stopped with its process tree and tried once more.
- `release/platform_release/changelog.py`: the `## [Unreleased]` entry read, written and stamped with line endings kept, a `### Breaking` heading read as a breaking change, and the working diff since a base, read without touching the index.
- `release/platform_release/public_text.py`: the public-text scan of a tree sent as a tar on stdin, against rules a deployment names in `PUBLIC_TEXT_RULES`; standard library only, so it runs on the host that holds the rules.
- `release/tests/`: tests for `versions`, `gitrepo`, `changelog` and `public_text`.

### Changed

- `deployment.Deployment` takes `fetch_limits`, the limit a fetch from each named remote gets; `deployment.configured()` returns the deployment, or None before `configure`.

## [2026.11.1] - 2026-11-29

### Changed

- `release/platform_release/deployment.py`: a deployment states its settings file, its own state folder, its test-node lock name and the words its commit messages must not carry with `deployment.configure`. The package holds no value for any of them: `testnode.settings_path`, `own_state` and `lock_path` and `llm.validate_message` raise `SettingsError` until the deployment is configured, and `PIPELINE_SETTINGS` still overrides the settings file.
- `release/tests/test_deployment.py`: tests that every deployment value raises until it is configured, and that no module names a deployment's settings file, state folder or lock.

## [2026.11.0] - 2026-11-29

### Added

- `release/platform_release/`: the release pipeline's generic core, versioned as `platform_release.__version__`. `statefolder` moves the pipeline's state folder and leaves a link behind, `testnode` holds the pipeline's lock files and the wait a local suite takes while an acceptance run holds the test node, `mail.without_real_mail` gives a process environment with no real mail sender, and `llm` writes the release commit messages from the changelog entry, with a diff-stat fallback and a replay ledger.
- `release/tests/`: tests for `llm` and `mail`.

## [2026.10.0] - 2026-10-09

### Added

- `hooks/` provides three best-effort hooks that make Mantle the agent's context store. `recall_context.py` (`UserPromptSubmit`) prints recalled artifacts into context, `store_file.py` (`PostToolUse` on `Write|Edit`) stores written files as artifacts, and `archive_transcript.py` (`SessionEnd`) stores the session transcript. When Mantle is down or refuses, a hook exits 0 with no output.
- `scripts/install_agent_env.py` reports drift between the hook sources and the installed copies. With `--install` it copies them into the agent's hooks directory.
- `mantle_target.py [home|dev]` points both the hooks and the agent's `mcpServers.mantle` entry at a single node, recorded in `mantle-target.json`. `mantle_hook_health.py` summarises the hook log, `mantle-hook.log`.
- Hooks authenticate to the target with either a static bearer token or an access token minted from the refresh token in `mantle-refresh-token`, which is kept outside every repository.

### Changed

- `hooks/embedder.py` uses the installed instrument package instead of a workspace checkout on `sys.path`.

### Removed

- The researcher workspace view under `vscode/`; it now lives with the research repositories.
