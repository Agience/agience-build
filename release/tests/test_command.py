"""The release command shell: the resumable step runner, the entry point's error mapping and the
command for a step not built yet."""

from __future__ import annotations

import argparse
import io
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import command as C  # noqa: E402


class State:
    """A release state held in memory: steps a step records, and how many saves it took."""

    def __init__(self, done=()):
        self.steps = {n: {"done": True} for n in done}
        self.saves = 0

    def done(self, name):
        return bool(self.steps.get(name, {}).get("done"))

    def save(self):
        self.saves += 1


def _step(name, ran, ok=True, records=True):
    def step(args, context, st):
        ran.append((name, args, context))
        if records:
            st.steps[name] = {"done": ok}
        return ok
    return step


def _clock(*times):
    it = iter(times)
    return lambda: next(it)


def test_every_step_runs_in_order_with_args_and_context_and_its_time_recorded():
    ran, lines, st = [], [], State()
    steps = [("a", _step("a", ran)), ("b", _step("b", ran))]
    code = C.run_steps(steps, "ARGS", "CTX", st, out=lines.append, clock=_clock(0, 61, 100, 100))
    assert code is None
    assert ran == [("a", "ARGS", "CTX"), ("b", "ARGS", "CTX")]
    assert st.steps["a"]["took_s"] == 61 and st.steps["b"]["took_s"] == 0
    assert st.saves == 2
    assert lines == ["── a", "   a took 1m01s", "── b", "   b took 0m00s"]


def test_a_step_done_earlier_is_skipped_so_a_run_resumes_where_it_stopped():
    ran, lines = [], []
    steps = [("a", _step("a", ran)), ("b", _step("b", ran))]
    assert C.run_steps(steps, None, None, State(done=["a"]), out=lines.append, clock=_clock(0, 5)) is None
    assert [n for n, _, _ in ran] == ["b"]
    assert lines[0] == "── a: done earlier"


def test_a_failed_step_stops_the_run_after_its_hook_and_the_next_step_never_runs():
    ran, lines, failed = [], [], []
    steps = [("a", _step("a", ran, ok=False)), ("b", _step("b", ran))]
    code = C.run_steps(steps, None, None, State(), out=lines.append,
                       on_failure=lambda n: (failed.append(n), lines.append("hook")),
                       clock=_clock(0, 1))
    assert code == 1
    assert [n for n, _, _ in ran] == ["a"] and failed == ["a"]
    assert lines[-2:] == ["hook", "stopped at a. Fix what it reports and run `run` again; it resumes here."]


def test_a_step_that_leaves_no_record_gets_no_time_written_and_no_save():
    ran, st = [], State()
    C.run_steps([("a", _step("a", ran, records=False))], None, None, st, out=lambda s: None,
                clock=_clock(0, 3))
    assert "a" not in st.steps and st.saves == 0


def test_stop_before_ends_the_run_with_its_code_before_that_step():
    ran = []
    steps = [("a", _step("a", ran)), ("b", _step("b", ran)), ("c", _step("c", ran))]
    code = C.run_steps(steps, None, None, State(), out=lambda s: None,
                       stop_before=lambda n: 0 if n == "b" else None, clock=_clock(0, 1))
    assert code == 0 and [n for n, _, _ in ran] == ["a"]


class Refused(Exception):
    pass


def _parser(func):
    p = argparse.ArgumentParser(prog="t")
    sub = p.add_subparsers(dest="command", required=True)
    sp = sub.add_parser("go")
    sp.add_argument("--n", type=int, default=0)
    sp.set_defaults(func=func)
    return p


def test_main_runs_the_chosen_command_with_the_context_built_from_its_args():
    seen = []
    code = C.main(lambda: _parser(lambda a, ctx: seen.append((a.n, ctx)) or 7), ["go", "--n", "3"],
                  errors=(Refused,), context=lambda a: f"ctx{a.n}")
    assert code == 7 and seen == [(3, "ctx3")]


def test_main_turns_a_named_error_into_exit_one_from_the_command_or_the_context():
    lines = []

    def refuse(a, ctx):
        raise Refused("no")
    assert C.main(lambda: _parser(refuse), ["go"], errors=(Refused,), out=lines.append) == 1
    assert C.main(lambda: _parser(lambda a, c: 0), ["go"], errors=(Refused,), out=lines.append,
                  context=lambda a: refuse(a, None)) == 1
    assert lines == ["error: no", "error: no"]


def test_main_lets_an_error_it_was_not_given_through():
    def boom(a, ctx):
        raise KeyError("k")
    with pytest.raises(KeyError):
        C.main(lambda: _parser(boom), ["go"], errors=(Refused,), out=lambda s: None)


def test_not_yet_does_nothing_and_says_which_phase_builds_it():
    lines = []
    assert C.not_yet("cut", 4, out=lines.append)(None, None) == 2
    assert lines == ["`cut` is built in phase 4 of the release plan and is not available yet; "
                     "nothing was done."]


def test_utf8_streams_reconfigures_each_stream_and_leaves_one_that_cannot_be():
    raw = io.BytesIO()
    s = io.TextIOWrapper(raw, encoding="cp1252")
    C.utf8_streams([s, object()])
    s.write("── é\n")
    s.flush()
    assert raw.getvalue().decode("utf-8") == "── é\n"
