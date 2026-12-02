"""The release command shell: the console a release writes to, the resumable step runner and the
entry point that maps a deployment's errors to an exit code.

A deployment keeps its own command table (an argparse parser whose subcommands set `func`), its own
steps and its own stop rules, and runs them through this shell:

- `utf8_streams` makes stdout and stderr UTF-8 and line-buffered, so a release redirected to a log
  is read while it runs and a Windows console prints the workspace's text;
- `run_steps` runs (name, step) pairs in order against a release state, skips each one the state
  records as done, times each one into the state, and stops at the first that fails, so the next run
  resumes there;
- `main` parses the arguments, builds the context the commands take, runs the chosen command and
  turns any of the deployment's named errors into `error: ...` and exit 1;
- `not_yet` is the command for a step the plan names but no phase has built."""

from __future__ import annotations

import argparse
import sys
import time
from typing import Any, Callable, Iterable, Optional, Protocol, Sequence


class StepState(Protocol):
    """What the runner needs from a release state: each step's record, whether a step is done,
    and a save after a step's time is written."""

    steps: dict

    def done(self, name: str) -> bool: ...

    def save(self) -> None: ...


#: A step takes the parsed arguments, the deployment's context and the release state, and says
#: whether it passed.
Step = Callable[[Any, Any, StepState], bool]
Out = Callable[[str], None]


def utf8_streams(streams: Optional[Iterable[Any]] = None) -> None:
    """stdout and stderr (or `streams`) reconfigured to UTF-8, unencodable characters replaced, and
    line-buffered; a stream that cannot be reconfigured is left as it is."""
    for stream in (sys.stdout, sys.stderr) if streams is None else streams:
        try:
            stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
        except (AttributeError, ValueError):
            pass


def run_steps(steps: Sequence[tuple[str, Step]], args: Any, context: Any, st: StepState, *,
              out: Out,
              stop_before: Optional[Callable[[str], Optional[int]]] = None,
              on_failure: Optional[Callable[[str], None]] = None,
              clock: Callable[[], float] = time.monotonic) -> Optional[int]:
    """Runs `steps` in order against `st`. None when every step is done; else the exit code.

    Before each step, `stop_before(name)` may end the run with its code (a run that prepares only
    the first steps). A step `st` records as done is skipped. Each step that runs is announced, and
    its time is printed and written to its record as `took_s` when the step left one. At the first
    step that fails, `on_failure(name)` runs, the stop is printed with how to resume, and the code
    is 1."""
    for name, step in steps:
        if stop_before is not None:
            code = stop_before(name)
            if code is not None:
                return code
        if st.done(name):
            out(f"── {name}: done earlier")
            continue
        out(f"── {name}")
        started = clock()
        ok = step(args, context, st)
        took = round(clock() - started)
        out(f"   {name} took {took // 60}m{took % 60:02d}s")
        if st.steps.get(name) is not None:
            st.steps[name]["took_s"] = took
            st.save()
        if not ok:
            if on_failure is not None:
                on_failure(name)
            out(f"stopped at {name}. Fix what it reports and run `run` again; it resumes here.")
            return 1
    return None


def main(build_parser: Callable[[], argparse.ArgumentParser], argv: Optional[list[str]], *,
         errors: Iterable[type[BaseException]],
         context: Optional[Callable[[Any], Any]] = None,
         out: Out = print) -> int:
    """The entry point: streams made UTF-8, `argv` parsed by the deployment's parser, the context
    built from the arguments (None without `context`), and the chosen command's `func(args,
    context)` run. Any of `errors` is printed as `error: ...` and gives exit 1."""
    utf8_streams()
    args = build_parser().parse_args(argv)
    caught = tuple(errors)
    try:
        ctx = context(args) if context is not None else None
        return args.func(args, ctx)
    except caught as e:
        out(f"error: {e}")
        return 1


def not_yet(step: str, phase: int, *, out: Out = print) -> Callable[[Any, Any], int]:
    """The command for `step`, which phase `phase` of the release plan builds: it says so, does
    nothing and gives exit 2."""
    def run(args: Any, context: Any) -> int:
        out(f"`{step}` is built in phase {phase} of the release plan and is not available yet; "
            "nothing was done.")
        return 2
    return run
