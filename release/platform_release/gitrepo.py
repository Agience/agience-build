"""Read-only git queries for one repository, and the bounded runner every release git call goes
through. Nothing here writes to a repository or a remote."""

from __future__ import annotations

import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import deployment
from .versions import SemVer, VersionError


class GitError(RuntimeError):
    pass


class GitTimeout(GitError):
    """A git call gave no answer within its limit, on each try, and was stopped with its process tree."""


class Stalled(subprocess.TimeoutExpired):
    """A call whose progress stood still for its stall limit, stopped with its process tree."""


#: Every git call ends within this. A remote query (RETRIED) that does not is stopped and tried again.
GIT_TIMEOUT_S = 300
#: ls-remote answers in under a second; one with no answer in this long is on a stalled share.
LS_REMOTE_TIMEOUT_S = 60
RETRIED = ("ls-remote", "fetch")
#: A read from a remote on a share (one the deployment names in `fetch_limits`) is tried this many times, on a
#: timeout or a failed exit: a share drops a listing mid-answer ('expected flush after ref listing') and answers
#: again a minute later. The waits between tries are SHARED_BACKOFF_S.
SHARED_TRIES = 3
SHARED_BACKOFF_S = (2.0, 5.0)
#: How often a call with a stall limit is checked for progress.
STALL_POLL_S = 2.0
#: A fetch from a share receives nothing while it negotiates: about 30 s on the share for a fetch with
#: nothing new. Until its first object arrives it is cut only past this, then on its stall limit.
NEGOTIATE_S = 120.0


def _kill_tree(p: subprocess.Popen) -> None:
    """Stop `p` and every process it started: git's own children (git-upload-pack on a share) hold its pipes."""
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True, timeout=30)
        else:
            os.killpg(p.pid, signal.SIGKILL)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        p.kill()
    except OSError:
        pass


def _normal_priority() -> None:
    """In the child before exec: back to nice 0 where the box allows it (root, or a raised RLIMIT_NICE)."""
    try:
        os.setpriority(os.PRIO_PROCESS, 0, 0)
    except (OSError, AttributeError):
        pass


def popen_kwargs() -> dict:
    """subprocess keywords for a bounded git call: its own process group, so its tree can be stopped, at
    normal priority, so short git I/O answers in seconds on a busy box though the caller runs at idle
    priority. Windows starts the child in NORMAL_PRIORITY_CLASS whatever its parent's class."""
    if os.name == "nt":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.NORMAL_PRIORITY_CLASS}
    return {"start_new_session": True, "preexec_fn": _normal_priority}


def _watch(p: subprocess.Popen, input, stall: float, progress: Callable[[], object], cap: float,
           first: float):
    """p.communicate, while progress() changes at least once in each `stall` seconds and for at most `cap`
    seconds in all: Stalled when it stands still that long, subprocess.TimeoutExpired past `cap`. Before
    progress() first changes, the limit is `first` instead of `stall`; Stalled carries the limit that held."""
    start = moved = time.monotonic()
    seen = progress()
    limit = first
    while True:
        try:
            return p.communicate(input=input, timeout=min(STALL_POLL_S, stall))
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        state = progress()
        if state != seen:
            seen, moved, limit = state, now, stall
        elif now - moved >= limit:
            raise Stalled(p.args, limit)
        if now - start >= cap:
            raise subprocess.TimeoutExpired(p.args, cap)


def run_bounded(argv: list[str], timeout: float, env: dict[str, str] | None = None, *, cwd=None,
                input=None, text: bool = True, progress: Optional[Callable[[], object]] = None,
                cap: float = GIT_TIMEOUT_S, first: Optional[float] = None) -> subprocess.CompletedProcess:
    """`argv` with its output captured, at normal priority (popen_kwargs), ended within `timeout` seconds:
    past it the whole process tree is stopped and subprocess.TimeoutExpired raised. With `progress`, a
    callable whose answer changes while the call gets somewhere (`receiving`), `timeout` is a stall limit
    instead: the call is stopped, raising Stalled, only when that answer stands still for `timeout` seconds,
    and in all at `cap`; until the answer first changes the limit is `first` (default `timeout`). The caller never waits on a pipe a stopped child's child still holds
    (subprocess.run's timeout does, on Windows). `input` goes to its stdin, else it reads nothing; with
    `text` False, input and output are bytes."""
    kw = popen_kwargs()
    if text:
        kw.update(text=True, encoding="utf-8", errors="replace")
    p = subprocess.Popen(argv, stdin=subprocess.DEVNULL if input is None else subprocess.PIPE,
                         stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd, **kw)
    try:
        if progress is None:
            out, err = p.communicate(input=input, timeout=timeout)
        else:
            out, err = _watch(p, input, timeout, progress, cap, timeout if first is None else first)
    except subprocess.TimeoutExpired as e:
        _kill_tree(p)
        try:
            p.communicate(timeout=5)
        except (subprocess.TimeoutExpired, OSError, ValueError):
            pass
        raise (Stalled if isinstance(e, Stalled) else subprocess.TimeoutExpired)(argv, e.timeout) from None
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def objects_dir(root: Path) -> Path:
    """The object store of the repository at `root`: its .git/objects, the common one of a worktree or a
    linked checkout (a .git file), or a bare repository's own."""
    root = Path(root)
    git_dir = root / ".git"
    if git_dir.is_file():
        text = git_dir.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            git_dir = (root / text[len("gitdir:"):].strip()).resolve()
            common = git_dir / "commondir"
            if common.is_file():
                git_dir = (git_dir / common.read_text(encoding="utf-8").strip()).resolve()
    elif not git_dir.is_dir():
        git_dir = root
    return git_dir / "objects"


def receiving(root: Path) -> Callable[[], tuple]:
    """What a fetch into the repository at `root` has received so far, as a value that changes while objects
    arrive: the size of each file in its pack folder (the pack being written included, read from the file
    itself, since a folder listing lags an open file on Windows) and the last change of each loose-object
    folder."""
    objects = objects_dir(root)

    def state() -> tuple:
        seen = []
        try:
            entries = list(os.scandir(objects))
        except OSError:
            return ()
        for e in entries:
            try:
                if e.name == "pack":
                    seen += [(f.name, os.stat(f.path).st_size) for f in os.scandir(e.path)]
                elif len(e.name) == 2:
                    seen.append((e.name, os.stat(e.path).st_mtime_ns))
            except OSError:
                continue
        return tuple(sorted(seen))
    return state


def _fetch_limit(args: tuple[str, ...] | list[str]) -> Optional[float]:
    """The configured deployment's `fetch_limits` for a fetch from a remote it names, else None."""
    configured = deployment.configured()
    if list(args[:1]) == ["fetch"] and configured is not None:
        limits = dict(configured.fetch_limits)
        named = [limits[a] for a in args[1:] if a in limits]
        if named:
            return min(named)
    return None


def limit_of(args: tuple[str, ...] | list[str]) -> float:
    """The limit for `git args`: LS_REMOTE_TIMEOUT_S for an ls-remote; for a fetch from a remote the
    configured deployment names in `fetch_limits`, that limit, as a stall limit (`bounded`): a remote on a
    share starts answering in seconds, and a fetch still receiving is never cut; else GIT_TIMEOUT_S."""
    if "ls-remote" in args:
        return LS_REMOTE_TIMEOUT_S
    limit = _fetch_limit(args)
    return GIT_TIMEOUT_S if limit is None else limit


def bounded(root: Path, args: tuple[str, ...] | list[str], env: dict[str, str] | None = None, *,
            cap: float = GIT_TIMEOUT_S) -> subprocess.CompletedProcess:
    """One try of `git -C root args` through run_bounded. A fetch from a remote the deployment names in
    `fetch_limits` is stopped (Stalled) only when it receives nothing (`receiving`) for that limit, or for
    NEGOTIATE_S before its first object, and in all at `cap`; any other call at limit_of(args) or `cap`,
    whichever is shorter."""
    argv = ["git", "-C", str(root), *args]
    if _fetch_limit(args) is not None:
        limit = limit_of(args)
        return run_bounded(argv, limit, env=env, progress=receiving(root), cap=cap,
                           first=max(limit, NEGOTIATE_S))
    return run_bounded(argv, min(limit_of(args), cap), env=env)


def _shared_read(args: tuple[str, ...]) -> bool:
    """`git args` is a RETRIED read from a remote the configured deployment names in `fetch_limits`."""
    configured = deployment.configured()
    if configured is None or not any(a in RETRIED for a in args[:1]):
        return False
    names = {name for name, _ in configured.fetch_limits}
    return any(a in names for a in args[1:])


def run_git(root: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    """`git -C root args`, each try through `bounded`. A read from a remote on a share is tried SHARED_TRIES
    times, waiting SHARED_BACKOFF_S between, while it times out or exits non-zero, and its last answer is
    returned; any other RETRIED call that times out is tried once more. Raises GitTimeout, naming the call,
    the repo and the limit, when no try answered."""
    shared = _shared_read(args)
    tries = SHARED_TRIES if shared else 2 if any(a in RETRIED for a in args[:1]) else 1
    limit = limit_of(args)
    proc = None
    stalled = False
    waited = limit
    for n in range(tries):
        if n and shared:
            time.sleep(SHARED_BACKOFF_S[min(n - 1, len(SHARED_BACKOFF_S) - 1)])
        try:
            proc = bounded(root, args, env=env)
        except subprocess.TimeoutExpired as e:
            stalled = isinstance(e, Stalled)
            waited = e.timeout if stalled else limit
            continue
        if proc.returncode == 0 or not shared:
            return proc
    if proc is not None:
        return proc
    said = {1: "", 2: ", twice"}.get(tries, f", {tries} tries")
    how = f"received nothing for {waited:g}s" if stalled else f"no answer in {limit:g}s"
    raise GitTimeout(f"git {' '.join(args)} in {Path(root).name}: {how}{said}; stopped")


def git(root: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> str:
    """`git -C root args` through run_git; `env`, where given, is added to this process's environment."""
    proc = run_git(root, *args, env={**os.environ, **env} if env else None)
    if check and proc.returncode != 0:
        raise GitError(f"git {' '.join(args)} in {root}: {proc.stderr.strip() or proc.returncode}")
    return proc.stdout


@dataclass(frozen=True)
class Change:
    status: str      # porcelain XY code, e.g. " M", "??", "D "
    path: str


def changes(root: Path) -> list[Change]:
    """Uncommitted changes, untracked files included, renames reported at their new path."""
    out = git(root, "status", "--porcelain=v1", "-z", "--untracked-files=all")
    items = out.split("\0")
    result: list[Change] = []
    i = 0
    while i < len(items):
        entry = items[i]
        if not entry:
            i += 1
            continue
        code, path = entry[:2], entry[3:]
        if code[0] in "RC":   # rename/copy: the next field is the old path
            i += 1
        result.append(Change(code, path))
        i += 1
    return result


def head(root: Path) -> str:
    return git(root, "rev-parse", "HEAD").strip()


def branch(root: Path) -> str:
    return git(root, "branch", "--show-current").strip()


def last_version_tag(root: Path) -> tuple[str, SemVer] | None:
    """The highest `vMAJOR.MINOR.PATCH` tag reachable from HEAD."""
    tags = git(root, "tag", "--merged", "HEAD", "--list", "v*").split()
    best: tuple[str, SemVer] | None = None
    for t in tags:
        try:
            v = SemVer.parse(t[1:])
        except VersionError:
            continue
        if best is None or v > best[1]:
            best = (t, v)
    return best


def changed_since(root: Path, ref: str | None) -> bool:
    """True when HEAD's tree differs from `ref`'s or the tree has uncommitted changes. Commits that change no
    file (a merge of the released `main` back into `next`) are no change."""
    if changes(root):
        return True
    if ref is None:
        return True
    return bool(git(root, "diff", "--name-only", ref, "HEAD").strip())


def recently_modified(root: Path, paths: list[str], seconds: float) -> list[str]:
    """Paths among `paths` whose mtime is within `seconds` of now (work arriving mid-release)."""
    now = time.time()
    hot = []
    for p in paths:
        try:
            if now - (root / p).stat().st_mtime < seconds:
                hot.append(p)
        except FileNotFoundError:
            continue
    return hot


def remote_heads(root: Path, remote: str, refs: list[str]) -> dict[str, str]:
    """`git ls-remote` for the given refs: ref -> sha (absent refs are omitted)."""
    out = git(root, "ls-remote", remote, *refs)
    heads = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref:
            heads[ref] = sha
    return heads


def remotes(root: Path) -> list[str]:
    return git(root, "remote").split()
