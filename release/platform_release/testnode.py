"""The lock files the pipeline takes, and the "acceptance instance is busy" lock local suites
wait on.

The acceptance instance runs on the same machine as the sessions' local test suites. While the
pipeline's test step installs a candidate and runs acceptance, it holds the test-node lock; a local
suite started through the wrapper waits until the lock is released, so the acceptance run gets the
CPU.

A lock file holds JSON: `{"pid": ..., "host": "<hostname>", "start": "<UTC ISO>", "build": "<id>"}`.
A lock is stale, and the next taker removes it and says so, when its start is older than the stale
timeout or its pid is no longer running. The pid is checked when the lock names this host (a pid
means nothing on another host), or, for a lock that names no host, when the taker checks pids. A lock
that cannot be created, read or removed (EAGAIN or EBUSY on the shared state folder, past IO_TRIES
tries) raises LockError; it is never treated as absent.

Settings (the deployment's settings file, `PIPELINE_SETTINGS` overrides; every key optional):
  "state": "path"                   the pipeline's state folder (builds.json, tested.json, ...);
                                    default the deployment's own state folder in its tree;
                                    PIPELINE_STATE overrides
  "test_node_lock": "path"          the lock file; default the deployment's lock name beside the
                                    settings file
  "test_node_stale_min": 150        minutes after which a held lock counts as stale

The wrapper, run before a local suite:
  python -m platform_release.testnode [--max-wait MIN] [--poll S] [-- command ...]
waits while the lock is held, then runs the command and returns its exit code (0 with no command).
Past --max-wait it exits 3 and runs nothing; a lock it cannot read is one RED line and exit 4.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterator, Optional

from .deployment import SettingsError, current, settings_path  # noqa: F401  (part of this module's interface)

Out = Callable[[str], None]

# A real test step holds the lock through the install (about 17 min), the wait for a running
# build (45 min) and acceptance; stale only well past all three.
STALE_MIN = 150
POLL_S = 5.0
TIMEOUT_EXIT = 3
LOCK_EXIT = 4


def _settings(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def sibling(role: str, cfg: Optional[dict] = None) -> str:
    """The repository name the settings' "siblings" map gives `role` (`cfg`, default the settings
    file). A missing file, map or role raises SettingsError naming the file and the key."""
    cfg = _settings(settings_path()) if cfg is None else cfg
    names = cfg.get("siblings") if isinstance(cfg, dict) else None
    name = names.get(role) if isinstance(names, dict) else None
    if not (isinstance(name, str) and name):
        raise SettingsError(f'HARNESS ERROR: {settings_path()} has no "siblings": {{"{role}": '
                            f'"<repository name>"}} entry; the pipeline cannot name that repository')
    return name


def repo_and_folder(name: str) -> tuple[str, str]:
    """A sibling name split into (repository, folder in it): "tools/app" is the folder app/ of the
    tools repository; a bare name is the repository's root ("")."""
    repo, _, folder = name.replace("\\", "/").strip("/").partition("/")
    return repo, folder.strip("/")


#: The files the stages write in the state folder: one of them in a second place is a second state.
STATE_FILES = ("builds.json", "tested.json", "release.json")


def own_state(cloud: Path) -> Path:
    """The live tree's own state folder, the deployment's state folder in `cloud` (a link once
    migrated)."""
    return Path(cloud) / current().state


def state_dir(cloud: Path, *, env=None, cfg: Optional[dict] = None) -> Path:
    """The pipeline's one state folder: `PIPELINE_STATE`, else "state" in the settings (`cfg`,
    default the settings file), else the own state folder."""
    env = os.environ if env is None else env
    if "PIPELINE_STATE" in env and not env["PIPELINE_STATE"].strip():
        raise ValueError("PIPELINE_STATE is set but empty; unset it or name the state folder")
    if env.get("PIPELINE_STATE"):
        return Path(env["PIPELINE_STATE"])
    cfg = _settings(settings_path()) if cfg is None else cfg
    return Path(cfg["state"]) if cfg.get("state") else own_state(cloud)


def stray_state(state: Path, cloud: Path) -> str:
    """Why a stage must not run, or "": the own state folder holds state files while the state
    folder is elsewhere, a second state no stage reads. A link to the state folder is the state
    folder."""
    own = own_state(cloud)
    if not own.is_dir() or own.resolve() == Path(state).resolve():
        return ""
    found = [name for name in STATE_FILES if (own / name).exists()]
    if not found:
        return ""
    return f"{own} holds {', '.join(found)} but the state folder is {state}; move them there"


def lock_path(cfg: dict, settings: Optional[Path] = None) -> Path:
    """The test-node lock: `test_node_lock`, or the deployment's lock name beside the settings file."""
    configured = cfg.get("test_node_lock")
    return Path(configured) if configured else (settings or settings_path()).parent / current().lock


def stale_s(cfg: dict) -> float:
    return float(cfg.get("test_node_stale_min", STALE_MIN)) * 60


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":                     # os.kill(pid, 0) on Windows sends CTRL_C_EVENT; never use it
        import ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = k32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return ctypes.get_last_error() == 5                  # access denied: it exists
        code = ctypes.c_ulong()
        ok = k32.GetExitCodeProcess(handle, ctypes.byref(code))
        k32.CloseHandle(handle)
        return bool(ok) and code.value == 259                    # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


#: This machine, as a lock names its holder.
HOST = socket.gethostname()
#: A lock in the shared state folder can fail to read or remove for a moment (EAGAIN, EBUSY).
IO_TRIES, IO_PAUSE_S = 5, 0.5


class LockError(RuntimeError):
    """A lock file that is there but cannot be read or removed."""


def _io(fn: Callable, what: str, path: Path):
    """fn(), tried IO_TRIES times on an OSError. FileNotFoundError and FileExistsError (the answers,
    not failures) pass through at once."""
    for n in range(1, IO_TRIES + 1):
        try:
            return fn()
        except (FileNotFoundError, FileExistsError):
            raise
        except OSError as e:
            if n == IO_TRIES:
                raise LockError(f"lock {path}: cannot {what} it after {IO_TRIES} tries: {e}") from e
            time.sleep(IO_PAUSE_S)


def read(path: Path) -> Optional[dict]:
    """What the lock holds, or None when there is no lock; LockError when it is there and cannot be
    read. A bare pid (older locks), or a pid followed by text (`<pid> pipeline-sync-live`), reads too."""
    try:
        text, mtime = _io(lambda: (path.read_text(encoding="utf-8", errors="replace").strip(),
                                   path.stat().st_mtime), "read", path)
    except FileNotFoundError:
        return None
    try:
        info = json.loads(text)
        info = info if isinstance(info, dict) else {"pid": info}
    except ValueError:
        lead = re.match(r"[0-9]+", text)
        info = {"pid": lead.group()} if lead else {}
    try:
        info["pid"] = int(info.get("pid", 0))
    except (TypeError, ValueError):
        info["pid"] = 0
    try:
        info["_t"] = datetime.fromisoformat(str(info["start"]).replace("Z", "+00:00")).timestamp()
    except (KeyError, ValueError):
        info["_t"] = mtime
    return info


def stale_why(info: dict, stale_after: float, *, check_pid: bool = True,
              now: Optional[float] = None, alive: Callable[[int], bool] = pid_alive) -> str:
    """Why a held lock is stale, or "" while it holds."""
    now = time.time() if now is None else now
    age = now - info["_t"]
    if age >= stale_after:
        return f"started {age / 60:.0f} min ago (stale after {stale_after / 60:.0f})"
    on = info.get("host")
    if (on == HOST if on else check_pid) and not alive(info["pid"]):
        return f"pid {info['pid']} is not running" + (f" on {on}" if on else "")
    return ""


def holder(info: dict) -> str:
    """`held by pid X on host Y since T`, the line a pass that finds the lock held writes."""
    since = info.get("start") or datetime.fromtimestamp(info["_t"], timezone.utc).isoformat(timespec="seconds")
    return f"held by pid {info['pid']} on host {info.get('host') or 'unknown'} since {since}"


def acquire(path: Path, *, build: str = "", stale_after: float = STALE_MIN * 60, check_pid: bool = True,
            out: Out = print, alive: Callable[[int], bool] = pid_alive) -> bool:
    """Take the lock, or False while another holder has it. A stale lock is taken over, with a line."""
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(3):
        try:
            fd = _io(lambda: os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY), "create", path)
        except FileExistsError:
            info = read(path)
            if info is None:
                continue                                         # released between open and read
            why = stale_why(info, stale_after, check_pid=check_pid, alive=alive)
            if not why:
                return False
            out(f"lock {path.name}: taking over a stale lock (build {info.get('build') or '-'}, {why})")
            try:
                _io(path.unlink, "remove", path)
            except FileNotFoundError:
                pass                                             # another taker removed it first
            continue
        start = datetime.now(timezone.utc).isoformat(timespec="seconds")
        os.write(fd, json.dumps({"pid": os.getpid(), "host": HOST, "start": start, "build": build}).encode())
        os.close(fd)
        return True
    return False


def release(path: Path) -> None:
    """Remove the lock if this process holds it (a taken-over lock belongs to its new holder). A
    lock that is there and cannot be read or removed raises LockError: a lock left behind without a
    word holds off every later pass."""
    info = read(path)
    if info is None or info["pid"] not in (os.getpid(), 0) or info.get("host", HOST) != HOST:
        return
    try:
        _io(path.unlink, "remove", path)
    except FileNotFoundError:
        pass


@contextmanager
def hold(path: Path, *, build: str = "", stale_after: float = STALE_MIN * 60, out: Out = print,
         alive: Callable[[int], bool] = pid_alive) -> Iterator[bool]:
    """Hold the lock for the block (yields False, holding nothing, while someone else has it).
    Released on any exit, a failure or exception included."""
    got = acquire(path, build=build, stale_after=stale_after, out=out, alive=alive)
    try:
        yield got
    finally:
        if got:
            release(path)


def wait(path: Path, *, stale_after: float = STALE_MIN * 60, max_wait: Optional[float] = None,
         poll: float = POLL_S, out: Out = print, sleep: Callable[[float], None] = time.sleep,
         clock: Callable[[], float] = time.monotonic, alive: Callable[[int], bool] = pid_alive) -> bool:
    """Wait while the lock is held and not stale. True when free; False past max_wait."""
    start, said = clock(), False
    while True:
        info = read(path)
        if info is None or stale_why(info, stale_after, alive=alive):
            if said:
                out(f"wait-test-node: the test node is free after {clock() - start:.0f}s; proceeding")
            return True
        if max_wait is not None and clock() - start >= max_wait:
            out(f"wait-test-node: the test node is still busy after {max_wait:.0f}s (build {info.get('build') or '-'});"
                " giving up, command not run")
            return False
        if not said:
            out(f"wait-test-node: the test node is busy (pid {info['pid']}, build {info.get('build') or '-'},"
                f" since {info.get('start', '?')}); waiting")
            said = True
        sleep(poll)


def main(argv: Optional[list] = None, out: Out = print) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    cmd: list = []
    if "--" in argv:
        i = argv.index("--")
        argv, cmd = argv[:i], argv[i + 1:]
    p = argparse.ArgumentParser(prog="wait-test-node",
                                description="Wait while the pipeline's acceptance run holds the test-node "
                                            "lock, then run the command.")
    p.add_argument("--max-wait", type=float, default=None, help="minutes; past it exit 3 without running")
    p.add_argument("--poll", type=float, default=POLL_S, help="seconds between checks")
    p.add_argument("--lock", default="", help="the lock file (default: the settings' test_node_lock, else the "
                                                       "deployment's lock beside the settings file)")
    a = p.parse_args(argv)
    settings = settings_path()
    cfg = _settings(settings)
    path = Path(a.lock) if a.lock else lock_path(cfg, settings)
    try:
        free = wait(path, stale_after=stale_s(cfg), poll=a.poll, out=out,
                    max_wait=None if a.max_wait is None else a.max_wait * 60)
    except LockError as e:                                # fails closed: the command does not run
        out(f"wait-test-node: RED: {e}")
        return LOCK_EXIT
    if not free:
        return TIMEOUT_EXIT
    if not cmd:
        return 0
    exe = shutil.which(cmd[0]) or cmd[0]                  # npm.cmd, pytest.exe on Windows
    return subprocess.call([exe, *cmd[1:]])


if __name__ == "__main__":
    sys.exit(main())
