"""What a deployment states about itself before it uses the generic modules: its settings file, its
own state folder, its test-node lock, the words its commit messages must not carry, the limit
a fetch from each of its remotes gets, the steps its outside calls run as (runner.STEPS) and the
repository that holds its release record, which a release never holds back (platform_manifest).

The package holds no value for any of these. A deployment calls `configure` once, when its
`platform_release` package loads; a module that needs one of them before that raises SettingsError.
`PIPELINE_SETTINGS` in the environment overrides the settings file."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional


class SettingsError(RuntimeError):
    """A name the pipeline reads from its settings is missing: the harness's failure, never the
    build's. The code holds no default for these names."""


@dataclass(frozen=True)
class Deployment:
    settings: Path                    # the settings file
    state: str                        # the own state folder, relative to the deployment's tree
    lock: str                         # the test-node lock's file name, beside the settings file
    banned: tuple[str, ...] = ()      # regular expressions for words a commit message must not carry
    fetch_limits: tuple[tuple[str, float], ...] = ()   # (remote, seconds) a fetch from it may receive nothing
    steps: tuple[tuple[str, float, int], ...] = ()     # (step, deadline in seconds, tries) beside runner.BASE_STEPS
    record_repo: str = ""             # the manifest repository holding the release record; never held

    def __post_init__(self):
        if not str(self.settings).strip() or not self.state.strip() or not self.lock.strip():
            raise SettingsError(f"a deployment names its settings file, state folder and lock: {self!r}")
        bad = [s for s in self.steps if len(s) != 3 or not str(s[0]).strip() or not s[1] > 0 or s[2] not in (1, 2)]
        if bad:
            raise SettingsError(f"a step is (name, deadline > 0, 1 or 2 tries): {bad!r}")


_current: Optional[Deployment] = None


def configure(deployment: Deployment) -> Deployment:
    """`deployment` as the configured one; runner.STEPS is refilled with its steps."""
    global _current
    _current = deployment
    from . import runner
    runner.refill(deployment)
    return deployment


def configured() -> Optional[Deployment]:
    """The configured deployment, or None before `configure`."""
    return _current


def current() -> Deployment:
    if _current is None:
        raise SettingsError("HARNESS ERROR: no deployment is configured; its platform_release package "
                            "calls platform_release.deployment.configure(...) when it loads")
    return _current


def settings_path() -> Path:
    """`PIPELINE_SETTINGS`, else the configured settings file."""
    return Path(os.environ.get("PIPELINE_SETTINGS") or current().settings)
