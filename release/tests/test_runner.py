"""The bounded runner: base steps plus the deployment's own, each call held to its step's deadline and
tries, and STEPS refilled in place when a deployment is configured."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import deployment as D  # noqa: E402
from platform_release import gitrepo as G  # noqa: E402
from platform_release import runner as R  # noqa: E402


@pytest.fixture
def restore():
    before = D.configured()
    yield
    D._current = before
    R.refill(before)


def _dep(**kw):
    return D.Deployment(settings=Path("s.json"), state="state", lock="l.lock", **kw)


def test_steps_are_the_base_steps_and_the_deployment_s_refilled_in_place(restore):
    held = R.STEPS
    D.configure(_dep(steps=(("ci read", 120, 2), ("board write", 60, 1))))
    assert R.STEPS is held
    assert R.STEPS == {"git": (G.GIT_TIMEOUT_S, 1), "stop": (60, 1), "ci read": (120, 2),
                       "board write": (60, 1)}
    D.configure(_dep())
    assert R.STEPS is held and R.STEPS == R.BASE_STEPS


@pytest.mark.parametrize("step", [("", 1, 1), ("x", 0, 1), ("x", 5, 3), ("x", 5)])
def test_a_step_is_a_name_a_deadline_and_one_or_two_tries(step):
    with pytest.raises(D.SettingsError, match="a step is"):
        _dep(steps=(step,))


def test_a_step_no_one_states_is_refused_by_name(restore):
    D.configure(_dep())
    with pytest.raises(KeyError, match="'ci read' is not a base step"):
        R.run(["true"], step="ci read")


def test_a_read_is_asked_twice_and_a_write_once_then_named(restore, monkeypatch):
    D.configure(_dep(steps=(("read", 7, 2), ("write", 9, 1))))
    calls = []

    def hang(argv, limit, env, **kw):
        calls.append(limit)
        raise subprocess.TimeoutExpired(argv, limit)

    monkeypatch.setattr(G, "run_bounded", hang)
    with pytest.raises(R.StepTimeout) as e:
        R.run(["x"], step="read")
    assert calls == [7, 7] and str(e.value) == "step read: no answer in 7s, twice; stopped"
    assert isinstance(e.value, subprocess.TimeoutExpired)
    calls.clear()
    with pytest.raises(R.StepTimeout, match=r"step write: no answer in 3s; stopped"):
        R.bind("write")(["x"], timeout=3)
    assert calls == [3]


def test_a_call_that_answers_returns_its_process(restore, monkeypatch):
    D.configure(_dep())
    done = subprocess.CompletedProcess(["git"], 0, "ok", "")
    monkeypatch.setattr(G, "run_bounded", lambda argv, limit, env, **kw: done)
    assert R.run(["git", "status"], step="git") is done


def test_a_stop_that_fails_is_left_to_the_caller(restore, monkeypatch):
    D.configure(_dep())

    def gone(*a, **kw):
        raise OSError("no taskkill")

    monkeypatch.setattr(G, "run_bounded", gone)
    assert R.stop_pid(12345) is None


def test_a_background_child_has_its_own_group_and_no_window():
    assert R.background_kw(nt=True) == {"creationflags": R.NO_WINDOW | R.NEW_GROUP}
    assert R.background_kw(nt=False) == {"start_new_session": True}
