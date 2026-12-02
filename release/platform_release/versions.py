"""Versions: the version of record per package, its agreement with every other declaration, and the
next version a release gives it.

A package has exactly one version of record (its `version` source). Any other file that
repeats the number (`also_declares`) must agree with it; `check` reports every disagreement, and a
release refuses while one exists, because a wheel whose metadata and `__version__` differ tells a
consumer two different things.
"""

from __future__ import annotations

import json
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol


class Repo(Protocol):
    """What versions reads of a package: its name, where its version of record lives and how it is
    written (`pyproject`, `package.json`, `none`, or a source declaration), and the other files that
    repeat the number. A deployment's manifest entry is one."""

    name: str
    version: str
    version_file: str | None
    also_declares: tuple[str, ...]


_SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
#: Lines that declare a version in Python or TypeScript sources.
_DECLARATION = re.compile(
    r"""^\s*(?:__version__|(?:export\s+)?const\s+(?:VERSION|version)|version)\s*[:=]\s*["']([^"']+)["']""",
    re.MULTILINE,
)


class VersionError(ValueError):
    pass


@dataclass(frozen=True, order=True)
class SemVer:
    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, text: str) -> "SemVer":
        m = _SEMVER.match(text.strip())
        if not m:
            raise VersionError(f"{text!r} is not MAJOR.MINOR.PATCH")
        return cls(int(m[1]), int(m[2]), int(m[3]))

    def bump(self, part: str) -> "SemVer":
        if part == "major":
            return SemVer(self.major + 1, 0, 0)
        if part == "minor":
            return SemVer(self.major, self.minor + 1, 0)
        if part == "patch":
            return SemVer(self.major, self.minor, self.patch + 1)
        raise VersionError(f"unknown bump {part!r}")

    def __str__(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}"


def read_record(repo: Repo, root: Path) -> SemVer | None:
    """The version of record, or None for an unversioned repository."""
    if repo.version == "none":
        return None
    path = root / repo.version_file
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise VersionError(f"{repo.name}: version file {repo.version_file} does not exist") from None
    if repo.version == "pyproject":
        project = tomllib.loads(text).get("project", {})
        if "version" not in project:
            raise VersionError(f"{repo.name}: pyproject.toml has no static [project] version")
        return SemVer.parse(project["version"])
    if repo.version == "package.json":
        return SemVer.parse(json.loads(text)["version"])
    found = _DECLARATION.findall(text)
    if len(found) != 1:
        raise VersionError(f"{repo.name}: {repo.version_file} declares {len(found)} versions, not 1")
    return SemVer.parse(found[0])


def declarations(repo: Repo, root: Path) -> dict[str, str]:
    """Every version each `also_declares` file states, keyed by file."""
    out: dict[str, str] = {}
    for rel in repo.also_declares:
        text = (root / rel).read_text(encoding="utf-8-sig")
        found = set(_DECLARATION.findall(text))
        if len(found) != 1:
            raise VersionError(f"{repo.name}: {rel} declares {sorted(found) or 'no'} versions, not 1")
        out[rel] = found.pop()
    return out


def check(repo: Repo, root: Path) -> list[str]:
    """Disagreements between the version of record and every other declaration (empty = agree)."""
    record = read_record(repo, root)
    if record is None:
        return []
    problems = []
    for rel, value in declarations(repo, root).items():
        if value != str(record):
            problems.append(f"{repo.name}: {rel} says {value}, the version of record "
                            f"({repo.version_file}) says {record}")
    return problems


def next_version(current: SemVer, last_tag: SemVer | None, changed: bool,
                 breaking: bool = False) -> tuple[SemVer, str]:
    """The version a release gives a package, and why.

    Unchanged since its last tag: no release. Changed, and the version of record was already moved
    past the last tag by hand: that version is used. Otherwise patch, or minor when the change
    breaks a contract.
    """
    if not changed:
        return current, "unchanged since its last tag"
    if last_tag is not None and current > last_tag:
        return current, f"already set past v{last_tag}"
    base = max(current, last_tag) if last_tag is not None else current
    if last_tag is None:
        return current, "first release of this package"
    part = "minor" if breaking else "patch"
    return base.bump(part), f"{part} bump from v{base}"


def write_record(repo: Repo, root: Path, version: SemVer) -> list[str]:
    """Set the version of record and every `also_declares` file to `version`; returns changed files."""
    changed: list[str] = []
    targets = [repo.version_file] if repo.version_file else []
    targets += list(repo.also_declares)
    for rel in targets:
        path = root / rel
        raw = path.read_bytes()
        bom = raw.startswith(b"\xef\xbb\xbf")
        crlf = b"\r\n" in raw
        text = raw.decode("utf-8-sig").replace("\r\n", "\n")
        if rel.endswith("pyproject.toml"):
            new, n = re.subn(r'(?m)^(version\s*=\s*)"[^"]+"', rf'\g<1>"{version}"', text, count=1)
        elif rel.endswith("package.json"):
            new, n = re.subn(r'("version"\s*:\s*)"[^"]+"', rf'\g<1>"{version}"', text, count=1)
        else:
            new, n = _DECLARATION.subn(lambda m: m.group(0).replace(m.group(1), str(version)), text, count=1)
        if n != 1:
            raise VersionError(f"{repo.name}: could not set the version in {rel}")
        if new != text:
            out = new.replace("\n", "\r\n") if crlf else new
            path.write_bytes((b"\xef\xbb\xbf" if bom else b"") + out.encode("utf-8"))
            changed.append(rel)
    return changed
