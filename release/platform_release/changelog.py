"""Each shipping repository's `CHANGELOG.md`: the `## [Unreleased]` entry a release requires, drafting
it ahead of time, and stamping it with the version at commit.

The file follows Keep a Changelog. `## [Unreleased]` holds what the next release ships; the release
renames it to `## [<version>] - <date>` (or the platform release id for an unversioned repository)
and opens a fresh, empty `## [Unreleased]` above it. A `### Breaking` heading in the entry makes the
version bump minor.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import gitrepo

FILE = "CHANGELOG.md"
_UNRELEASED = re.compile(r"(?m)^## \[?Unreleased\]?[ \t]*$")
_NEXT = re.compile(r"(?m)^## ")


class ChangelogError(RuntimeError):
    pass


def header(title: str) -> str:
    return (f"# Changelog\n\nAll notable changes to `{title}` are recorded here. The format follows\n"
            "[Keep a Changelog](https://keepachangelog.com/en/1.1.0/).\n\n## [Unreleased]\n")


def unreleased(text: str) -> str | None:
    """The body of the `## [Unreleased]` section (None when the file has no such section)."""
    m = _UNRELEASED.search(text)
    if not m:
        return None
    rest = text[m.end():]
    n = _NEXT.search(rest)
    return (rest[: n.start()] if n else rest).strip("\n")


def entry(root: Path) -> str:
    """The repository's unreleased entry, or "" when there is none."""
    path = root / FILE
    if not path.exists():
        return ""
    return (unreleased(path.read_text(encoding="utf-8")) or "").strip()


def breaking(entry_text: str) -> bool:
    return bool(re.search(r"(?m)^### Breaking\s*$", entry_text))


def write_unreleased(root: Path, body: str, title: str) -> None:
    """Put `body` in the `## [Unreleased]` section, creating the file or the section if needed."""
    path = root / FILE
    raw = path.read_bytes() if path.exists() else b""
    crlf = b"\r\n" in raw
    text = raw.decode("utf-8").replace("\r\n", "\n") if raw else header(title)
    m = _UNRELEASED.search(text)
    if not m:
        first = _NEXT.search(text)
        at = first.start() if first else len(text)
        text = text[:at].rstrip("\n") + "\n\n## [Unreleased]\n\n" + text[at:]
        m = _UNRELEASED.search(text)
    rest = text[m.end():]
    n = _NEXT.search(rest)
    after = rest[n.start():] if n else ""
    text = text[: m.end()] + "\n\n" + body.strip() + "\n" + ("\n" + after if after else "")
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))


def stamp(root: Path, label: str, date: str) -> bool:
    """Rename `## [Unreleased]` to `## [<label>] - <date>` and open a fresh one above it. False when
    there is nothing to stamp."""
    path = root / FILE
    if not path.exists():
        return False
    raw = path.read_bytes()
    crlf = b"\r\n" in raw
    text = raw.decode("utf-8").replace("\r\n", "\n")
    m = _UNRELEASED.search(text)
    if not m or not (unreleased(text) or "").strip():
        return False
    text = text[: m.start()] + f"## [Unreleased]\n\n## [{label}] - {date}" + text[m.end():]
    path.write_bytes((text.replace("\n", "\r\n") if crlf else text).encode("utf-8"))
    return True


def working_diff(root: Path, base: str, exclude: tuple[str, ...] = ()) -> tuple[list[tuple[str, int]], str]:
    """(lines changed per file, diff) between `base` and the working tree, untracked files included,
    deletions as header lines only, leaving out `exclude` (the files a release never ships). Built in
    a temporary index, so the repository's own index is never touched."""
    skip = [f":!{FILE}"] + [f":!{p}" for p in exclude]
    with tempfile.TemporaryDirectory() as tmp:
        env = dict(os.environ, GIT_INDEX_FILE=str(Path(tmp) / "index"))

        def git(*args: str) -> str:
            p = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                               encoding="utf-8", errors="replace", env=env)
            if p.returncode != 0:
                raise ChangelogError(f"git {' '.join(args)} in {root}: {p.stderr.strip()[-300:]}")
            return p.stdout

        git("read-tree", "HEAD")
        git("add", "-A", "--", ".", *skip)
        stat = []
        for line in git("diff", "--cached", "--numstat", "--no-renames", base, "--", ".", *skip).splitlines():
            a, d, p = line.split("\t", 2)
            stat.append((p, (int(a) if a.isdigit() else 0) + (int(d) if d.isdigit() else 0)))
        diff = git("diff", "--cached", "--no-color", "--no-ext-diff", "-M", "--irreversible-delete", base,
                   "--", ".", *skip)
    return stat, diff


def base_of(root: Path, branch: str, remote: str) -> str:
    """What the next release is measured from: the last version tag, else what `remote`'s branch
    last showed, else HEAD."""
    tag = gitrepo.last_version_tag(root)
    if tag:
        return tag[0]
    ref = f"refs/remotes/{remote}/{branch}"
    have = gitrepo.git(root, "rev-parse", "--verify", "--quiet", ref, check=False).strip()
    return ref if have else "HEAD"
