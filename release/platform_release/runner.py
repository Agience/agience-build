"""The one runner for every outside call a release stage makes: git, stopping a process tree, and each
call a deployment names as a step of its own (a CI node, a board, a live check).

Each call names its step, and STEPS gives the step its deadline and its tries. Past the deadline the call's
whole process tree is stopped (gitrepo.run_bounded). A step with two tries is a read that is safe to ask
again, and it is asked once more; a write is never sent twice. When no try answers, StepTimeout names the
step, the deadline and the tries. StepTimeout is a subprocess.TimeoutExpired, so a caller that already
handles a timeout handles this one.

STEPS holds the base steps, `git` and `stop`, and the steps the configured deployment states
(`Deployment.steps`). `deployment.configure` refills it in place, so a reference to STEPS stays current.
The runner takes no lock.
"""
from __future__ import annotations

import functools
import os
import subprocess
from typing import Optional

from . import deployment, gitrepo

#: The steps every deployment has: step -> (deadline in seconds, tries).
BASE_STEPS = {
    "git": (gitrepo.GIT_TIMEOUT_S, 1),
    "stop": (60, 1),            # stopping a process tree
}

#: step -> (deadline in seconds, tries): BASE_STEPS and the configured deployment's steps.
STEPS: dict = {}


def refill(dep: Optional[deployment.Deployment]) -> dict:
    """STEPS, refilled in place with BASE_STEPS and `dep`'s steps (none when `dep` is None)."""
    STEPS.clear()
    STEPS.update(BASE_STEPS)
    for name, deadline, tries in (dep.steps if dep is not None else ()):
        STEPS[name] = (deadline, tries)
    return STEPS


refill(deployment.configured())


class StepTimeout(subprocess.TimeoutExpired):
    """A step that did not answer in its deadline on any try; its process trees were stopped."""

    def __init__(self, step: str, cmd, timeout: float, tries: int):
        super().__init__(cmd, timeout)
        self.step, self.tries = step, tries

    def __str__(self) -> str:
        return (f"step {self.step}: no answer in {self.timeout:g}s{', twice' if self.tries == 2 else ''}; "
                "stopped")


def run(argv, *, step: str, timeout: Optional[float] = None, tries: Optional[int] = None, env=None, cwd=None,
        input=None, text: bool = True, capture_output: bool = True, **_ignored) -> subprocess.CompletedProcess:
    """`argv` as step `step`, output captured, within the step's deadline (`timeout` when given) and tries
    (`tries` when given): its CompletedProcess, or StepTimeout when no try answered. The keywords match
    subprocess.run's, so `bind(step)` stands where a caller takes a `run`. A step neither BASE_STEPS nor
    the deployment names is a KeyError naming it."""
    if step not in STEPS:
        raise KeyError(f"step {step!r} is not a base step or one the deployment states: {sorted(STEPS)}")
    limit, n = STEPS[step]
    limit = limit if timeout is None else timeout
    n = n if tries is None else tries
    for _ in range(n):
        try:
            return gitrepo.run_bounded(list(argv), limit, env, cwd=cwd, input=input, text=text)
        except subprocess.TimeoutExpired:
            continue
    raise StepTimeout(step, list(argv), limit, n)


def bind(step: str):
    """`run` for step `step`: a callable with subprocess.run's shape."""
    return functools.partial(run, step=step)


def start(step: str, argv, **popen_kw) -> subprocess.Popen:
    """Start `argv` as step `step` and return at once: for a process whose caller bounds it with its own
    deadline, or that runs detached."""
    return subprocess.Popen(list(argv), **popen_kw)


#: CREATE_NO_WINDOW and CREATE_NEW_PROCESS_GROUP, by value, so the keywords read the same off Windows.
NO_WINDOW, NEW_GROUP = 0x08000000, 0x00000200


def background_kw(nt: bool = os.name == "nt") -> dict:
    """Popen keywords for a child that outlives its caller with no window: on Windows its own process
    group and a console with no window (CREATE_NO_WINDOW), which each console program it starts in turn
    shares, so none of them opens a window over the desk; elsewhere its own session."""
    if nt:
        return {"creationflags": NO_WINDOW | NEW_GROUP}
    return {"start_new_session": True}


def stop_pid(pid: int) -> None:
    """Stop `pid` and its tree on Windows (taskkill /T /F), as the stop step; a stop that fails or hangs is
    left to the caller's own check."""
    try:
        run(["taskkill", "/PID", str(pid), "/T", "/F"], step="stop")
    except (OSError, subprocess.SubprocessError):
        pass
