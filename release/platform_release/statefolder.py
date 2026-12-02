"""`pipeline state migrate`: move the live tree's own state folder to another folder (the shared folder)
and leave a link to it in its place, so every default path reads the moved state.

One pass, in this order; it changes nothing until every check has passed:

1. the own folder is already a link to the destination: "already migrated", exit 0;
2. the destination holds a migrate.log: another host migrated there first and its state is the
   state; refused, naming that line (this host takes the folder with the "state" setting or
   PIPELINE_STATE, never by migrating into it);
3. a plan over every file in the own folder (a top-level `.*.lock` belongs to the pass holding it
   and is not copied):
   - absent at the destination: copied;
   - the same bytes there (sha256): left;
   - different bytes, a `*.log`: copied beside it as `<stem>.local-<day>.log`;
   - different bytes, any other file: refused, naming the file and both hashes;
4. a test link beside the own folder proves this host may make one;
5. the copies, each checked by sha256;
6. the own folder is renamed `<name>.local-<day>` (kept, nothing deleted), the link takes its
   name, and every planned file is checked by sha256 again through the link;
7. one line in `<destination>/migrate.log`.

A failure at 5 or 6 puts the own folder back under its name. The caller holds every stage lock and
refuses in the release window.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path
from typing import Callable, Optional

Out = Callable[[str], None]


class MigrateError(Exception):
    pass


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def is_link_to(own: Path, dest: Path) -> bool:
    return own.is_symlink() and own.resolve() == dest.resolve()


def _is_lock(rel: str) -> bool:
    return "/" not in rel and rel.startswith(".") and rel.endswith(".lock")


def _files(root: Path) -> list[str]:
    """Every file under `root` but its top-level locks, relative and in posix form, sorted."""
    found = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for name in filenames:
            rel = (Path(dirpath) / name).relative_to(root).as_posix()
            if not _is_lock(rel):
                found.append(rel)
    return sorted(found)


def plan(own: Path, dest: Path, day: str) -> list[tuple[str, str, str]]:
    """(source rel, destination rel, sha256) for each file to copy or already there; raises on a
    differing file that is not a log."""
    rows, clash = [], []
    for rel in _files(own) if own.is_dir() else []:
        digest = sha256(own / rel)
        target = rel
        there = dest / target
        if there.is_file() and sha256(there) != digest:
            if not rel.endswith(".log"):
                clash.append(f"{rel} (here {digest[:12]}, there {sha256(there)[:12]})")
                continue
            target = rel[: -len(".log")] + f".local-{day}.log"
            there = dest / target
            if there.is_file() and sha256(there) != digest:
                clash.append(f"{rel} as {target} (here {digest[:12]}, there {sha256(there)[:12]})")
                continue
        rows.append((rel, target, digest))
    if clash:
        raise MigrateError(f"{len(clash)} file(s) differ at {dest}: {'; '.join(clash)}")
    return rows


def _free(path: Path) -> Path:
    if not os.path.lexists(path):
        return path
    for n in range(2, 100):
        other = path.with_name(f"{path.name}-{n}")
        if not os.path.lexists(other):
            return other
    raise MigrateError(f"no free name beside {path}")


def _link(target: Path, at: Path) -> None:
    try:
        os.symlink(target, at, target_is_directory=True)
    except (OSError, NotImplementedError) as e:
        raise MigrateError(f"this host cannot make the link {at} -> {target}: {e}")
    if not at.is_dir() or at.resolve() != target.resolve():
        os.unlink(at)
        raise MigrateError(f"the link {at} does not resolve to {target}")


def migrate(own: Path, dest: Path, *, day: str, at: str, on: str, dry: bool = False,
            out: Out = print) -> Optional[Path]:
    """Run the migration; returns where the own folder was kept (None: already migrated, or dry)."""
    own, dest = Path(own), Path(dest)
    if is_link_to(own, dest):
        out(f"pipeline state migrate: already migrated ({own} -> {dest})")
        return None
    if own.is_symlink():
        raise MigrateError(f"{own} is a link to {own.resolve()}, not to {dest}")
    if own.exists() and not own.is_dir():
        raise MigrateError(f"{own} is not a folder")
    if own.resolve() == dest.resolve():
        raise MigrateError(f"the destination {dest} is the own folder {own}")
    if not dest.is_dir():
        raise MigrateError(f"no destination folder at {dest}")
    if (dest / "migrate.log").is_file():
        rows = [ln for ln in (dest / "migrate.log").read_text(encoding="utf-8").splitlines() if ln.strip()]
        raise MigrateError(f"{dest} was migrated to before ({rows[-1] if rows else 'an empty migrate.log'}); "
                           f'this host takes it as its state folder with the "state" setting or '
                           f"PIPELINE_STATE, not migrate")
    rows = plan(own, dest, day)
    copy = [r for r in rows if not (dest / r[1]).is_file()]
    kept = [r for r in copy if r[0] != r[1]]
    said = (f"{len(copy)} copied ({len(kept)} logs kept as .local-{day}.log), "
            f"{len(rows) - len(copy)} already there")
    if dry:
        for rel, target, digest in copy:
            out(f"pipeline state migrate --dry: copy {rel} -> {dest / target} ({digest[:12]})")
        out(f"pipeline state migrate --dry: {own} -> {dest}: {said}; nothing changed")
        return None
    probe = _free(own.parent / ".pipeline-link-test")
    _link(dest, probe)
    os.unlink(probe)
    for rel, target, digest in copy:
        there = dest / target
        there.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(own / rel, there)
        if sha256(there) != digest:
            raise MigrateError(f"{there} does not match {own / rel} after the copy; the own folder is unchanged")
    backup = _free(own.with_name(f"{own.name}.local-{day}"))
    link = _free(own.parent / f".{own.name}.link")
    _link(dest, link)
    moved = False
    try:
        if own.exists():
            os.rename(own, backup)
            moved = True
        os.rename(link, own)
    except OSError as e:
        if os.path.lexists(link):
            os.unlink(link)
        if moved:
            os.rename(backup, own)
        raise MigrateError(f"could not put the link in place of {own}: {e}; the own folder is unchanged")
    bad = [target for _, target, digest in rows if sha256(own / target) != digest]
    if bad:
        raise MigrateError(f"through the link {own}, {len(bad)} file(s) differ: {', '.join(bad)}; "
                           f"the originals are in {backup}")
    line = f"{at} [{on}] migrated {own} -> {dest}: {said}; the own folder is kept at {backup}"
    with (dest / "migrate.log").open("a", encoding="utf-8") as f:
        f.write(line + "\n")
    out(f"pipeline state migrate: {line}")
    return backup if moved else None
