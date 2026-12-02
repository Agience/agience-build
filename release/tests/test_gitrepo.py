"""Read-only git queries over a real repository, the limit each git call gets, and a bounded call
stopped at its limit and tried once more when it is a remote read."""

from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import deployment as D  # noqa: E402
from platform_release import gitrepo as G  # noqa: E402
from platform_release.versions import SemVer  # noqa: E402


def _limits(monkeypatch, **seconds):
    """A configured deployment whose fetch limits are `seconds` (remote -> limit)."""
    monkeypatch.setattr(D, "_current", D.Deployment(Path("s.toml"), "state", "lock",
                                                    fetch_limits=tuple(seconds.items())))


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "a.txt").write_text("a\n", encoding="utf-8")
    _git(root, "add", "a.txt")
    _git(root, "commit", "-q", "-m", "one")
    return root


def test_head_and_branch(repo):
    assert G.head(repo) == _git(repo, "rev-parse", "HEAD").strip()
    assert G.branch(repo) == "main"


def test_changes_reports_untracked_modified_and_renamed_paths(repo):
    assert G.changes(repo) == []
    (repo / "a.txt").write_text("b\n", encoding="utf-8")
    (repo / "new dir").mkdir()
    (repo / "new dir" / "n.txt").write_text("n\n", encoding="utf-8")
    got = {c.path: c.status for c in G.changes(repo)}
    assert got == {"a.txt": " M", "new dir/n.txt": "??"}
    _git(repo, "checkout", "-q", "--", "a.txt")
    _git(repo, "mv", "a.txt", "b.txt")
    got = {c.path: c.status for c in G.changes(repo)}
    assert got["b.txt"].startswith("R") and "a.txt" not in got


def test_the_last_version_tag_is_the_highest_semver_reachable(repo):
    assert G.last_version_tag(repo) is None
    for tag in ("v0.1.9", "v0.1.10", "vnext", "v0.2"):
        _git(repo, "tag", tag)
    assert G.last_version_tag(repo) == ("v0.1.10", SemVer(0, 1, 10))


def test_changed_since_sees_the_tree_and_uncommitted_work_not_empty_commits(repo):
    _git(repo, "tag", "v0.1.0")
    assert G.changed_since(repo, "v0.1.0") is False
    _git(repo, "commit", "-q", "--allow-empty", "-m", "empty")
    assert G.changed_since(repo, "v0.1.0") is False
    (repo / "u.txt").write_text("u\n", encoding="utf-8")
    assert G.changed_since(repo, "v0.1.0") is True
    _git(repo, "add", "u.txt")
    _git(repo, "commit", "-q", "-m", "two")
    assert G.changed_since(repo, "v0.1.0") is True
    assert G.changed_since(repo, None) is True


def test_recently_modified_names_only_the_fresh_existing_paths(repo):
    old = time.time() - 3600
    os.utime(repo / "a.txt", (old, old))
    (repo / "hot.txt").write_text("h\n", encoding="utf-8")
    assert G.recently_modified(repo, ["a.txt", "hot.txt", "gone.txt"], 600) == ["hot.txt"]


def test_remote_heads_and_remotes(repo, tmp_path):
    bare = tmp_path / "bare.git"
    subprocess.run(["git", "init", "-q", "--bare", str(bare)], check=True)
    _git(repo, "remote", "add", "up", str(bare))
    _git(repo, "push", "-q", "up", "main")
    assert G.remotes(repo) == ["up"]
    heads = G.remote_heads(repo, "up", ["refs/heads/main", "refs/heads/absent"])
    assert heads == {"refs/heads/main": G.head(repo)}


def test_a_failing_call_raises_git_error_unless_unchecked(repo):
    with pytest.raises(G.GitError, match="rev-parse"):
        G.git(repo, "rev-parse", "--verify", "no-such-ref")
    assert G.git(repo, "rev-parse", "--verify", "--quiet", "no-such-ref", check=False) == ""


def test_each_call_gets_its_limit(monkeypatch):
    monkeypatch.setattr(D, "_current", None)
    assert G.limit_of(("fetch", "--quiet", "near", "a:b")) == G.GIT_TIMEOUT_S
    _limits(monkeypatch, near=30)
    assert G.limit_of(("ls-remote", "near")) == G.LS_REMOTE_TIMEOUT_S
    assert G.limit_of(("fetch", "--quiet", "near", "a:b")) == 30
    assert G.limit_of(("fetch", "--quiet", "far", "a:b")) == G.GIT_TIMEOUT_S
    assert G.limit_of(("push", "near", "a:b")) == G.GIT_TIMEOUT_S


def _fake(monkeypatch, answers):
    """run_bounded answers from `answers` in turn: an int is a failed exit, None a hang, else stdout."""
    calls, waits = [], []

    def run(argv, timeout, env=None, **k):
        calls.append(timeout)
        got = answers[len(calls) - 1]
        if got is None:
            raise subprocess.TimeoutExpired(argv, timeout)
        if isinstance(got, int):
            return subprocess.CompletedProcess(argv, got, "", "fatal: expected flush after ref listing")
        return subprocess.CompletedProcess(argv, 0, got, "")
    monkeypatch.setattr(G, "run_bounded", run)
    monkeypatch.setattr(G.time, "sleep", waits.append)
    return calls, waits


def test_a_stalled_read_from_another_remote_is_tried_once_more_then_named(repo, monkeypatch):
    calls, waits = _fake(monkeypatch, [None, None, None])
    _limits(monkeypatch, near=30)
    with pytest.raises(G.GitTimeout, match=r"git fetch far in r: no answer in 300s, twice; stopped"):
        G.run_git(repo, "fetch", "far")
    assert calls == [G.GIT_TIMEOUT_S] * 2 and waits == []
    calls.clear()
    with pytest.raises(G.GitTimeout, match=r"git status in r: no answer in 300s; stopped"):
        G.run_git(repo, "status")
    assert calls == [G.GIT_TIMEOUT_S]


def test_a_hung_read_from_a_remote_on_a_share_is_stopped_after_its_tries(repo, monkeypatch):
    calls, waits = _fake(monkeypatch, [None, None, None])
    _limits(monkeypatch, near=30)
    with pytest.raises(G.GitTimeout, match=r"git fetch near in r: no answer in 30s, 3 tries; stopped"):
        G.run_git(repo, "fetch", "near")
    assert calls == [30] * G.SHARED_TRIES and waits == list(G.SHARED_BACKOFF_S)


def test_a_dropped_listing_on_a_share_is_read_again(repo, monkeypatch):
    calls, waits = _fake(monkeypatch, [128, None, "listed"])
    _limits(monkeypatch, near=30)
    assert G.run_git(repo, "ls-remote", "near").stdout == "listed"
    assert calls == [G.LS_REMOTE_TIMEOUT_S] * 3 and waits == list(G.SHARED_BACKOFF_S)


def test_a_read_from_a_share_that_fails_every_try_is_a_git_error(repo, monkeypatch):
    calls, _ = _fake(monkeypatch, [128, 128, 128])
    _limits(monkeypatch, near=30)
    with pytest.raises(G.GitError, match="expected flush after ref listing"):
        G.git(repo, "ls-remote", "near")
    assert len(calls) == G.SHARED_TRIES


def test_a_failed_exit_from_another_remote_is_not_tried_again(repo, monkeypatch):
    calls, waits = _fake(monkeypatch, [128])
    _limits(monkeypatch, near=30)
    assert G.run_git(repo, "ls-remote", "far").returncode == 128
    assert len(calls) == 1 and waits == []


def test_run_bounded_stops_a_call_past_its_limit_and_passes_input():
    t = time.monotonic()
    with pytest.raises(subprocess.TimeoutExpired):
        G.run_bounded([sys.executable, "-c", "import time; time.sleep(30)"], 1)
    assert time.monotonic() - t < 15
    done = G.run_bounded([sys.executable, "-c", "import sys; print(sys.stdin.read().upper())"], 30, input="hi")
    assert done.returncode == 0 and done.stdout.strip() == "HI"


def test_a_fetch_from_a_share_that_receives_nothing_is_named_stalled(repo, monkeypatch):
    def run(argv, timeout, env=None, **k):
        assert k["progress"] is not None and k["cap"] == G.GIT_TIMEOUT_S
        raise G.Stalled(argv, timeout)
    monkeypatch.setattr(G, "run_bounded", run)
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    _limits(monkeypatch, near=30)
    with pytest.raises(G.GitTimeout, match=r"git fetch near in r: received nothing for 30s, 3 tries; stopped"):
        G.run_git(repo, "fetch", "near")


def test_a_call_that_keeps_moving_runs_past_its_stall_limit(monkeypatch):
    monkeypatch.setattr(G, "STALL_POLL_S", 0.2)
    ticks = iter(range(10 ** 6))
    t = time.monotonic()
    done = G.run_bounded([sys.executable, "-c", "import time; time.sleep(3); print('ok')"], 1,
                         progress=lambda: next(ticks), cap=60)
    assert done.stdout.strip() == "ok" and time.monotonic() - t >= 3


def test_a_call_that_stands_still_is_stopped_as_stalled_and_the_cap_holds(monkeypatch):
    monkeypatch.setattr(G, "STALL_POLL_S", 0.2)
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]
    t = time.monotonic()
    with pytest.raises(G.Stalled):
        G.run_bounded(sleeper, 1, progress=lambda: 0, cap=60)
    assert time.monotonic() - t < 15
    ticks = iter(range(10 ** 6))
    with pytest.raises(subprocess.TimeoutExpired) as cut:
        G.run_bounded(sleeper, 1, progress=lambda: next(ticks), cap=2)
    assert not isinstance(cut.value, G.Stalled) and time.monotonic() - t < 30


def test_a_call_that_receives_nothing_while_it_negotiates_runs_to_its_first_limit(monkeypatch):
    monkeypatch.setattr(G, "STALL_POLL_S", 0.2)
    t = time.monotonic()

    def arriving():
        """Nothing for 3 s, then a new answer every 0.1 s: objects arriving until the call ends."""
        return int(max(0.0, time.monotonic() - t - 3) * 10)

    def moved():
        """Nothing for 3 s, then one change and nothing after it."""
        return time.monotonic() - t > 3

    done = G.run_bounded([sys.executable, "-c", "import time; time.sleep(4); print('ok')"], 1,
                         progress=arriving, cap=60, first=10)
    assert done.stdout.strip() == "ok"
    t = time.monotonic()
    with pytest.raises(G.Stalled) as cut:
        G.run_bounded([sys.executable, "-c", "import time; time.sleep(30)"], 1, progress=moved, cap=60, first=10)
    assert cut.value.timeout == 1 and 3 < time.monotonic() - t < 15
    t = time.monotonic()
    with pytest.raises(G.Stalled) as cut:
        G.run_bounded([sys.executable, "-c", "import time; time.sleep(30)"], 1, progress=lambda: 0, cap=60, first=2)
    assert cut.value.timeout == 2 and time.monotonic() - t < 15


def test_a_share_fetch_gets_the_negotiate_limit_before_its_first_object(repo, monkeypatch):
    seen = {}
    def run(argv, timeout, env=None, **k):
        seen.update(k, timeout=timeout)
        raise G.Stalled(argv, k["first"])
    monkeypatch.setattr(G, "run_bounded", run)
    monkeypatch.setattr(G.time, "sleep", lambda s: None)
    _limits(monkeypatch, near=20)
    with pytest.raises(G.GitTimeout, match=r"received nothing for 120s, 3 tries"):
        G.run_git(repo, "fetch", "near")
    assert seen["timeout"] == 20 and seen["first"] == G.NEGOTIATE_S == 120


def test_receiving_reads_the_object_store_of_a_worktree(repo, tmp_path):
    other = tmp_path / "wt"
    _git(repo, "worktree", "add", "-q", str(other))
    assert G.objects_dir(other).resolve() == (repo / ".git" / "objects").resolve()
    seen = G.receiving(other)
    before = seen()
    (other / "b.txt").write_text("b\n", encoding="utf-8")
    _git(other, "add", "b.txt")
    _git(other, "commit", "-q", "-m", "two")
    _git(repo, "repack", "-q", "-a", "-d")
    assert seen() != before
