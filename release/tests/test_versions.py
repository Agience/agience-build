"""Versions parse, bump and order; every declaration agrees with the version of record; a release
rewrites exactly the declarations, keeping line endings and the byte-order mark."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import versions as V  # noqa: E402


@dataclass(frozen=True)
class Pkg:
    """A package as versions reads it (versions.Repo)."""

    name: str
    version: str
    also_declares: tuple[str, ...] = ()

    @property
    def version_file(self) -> str | None:
        return {"pyproject": "pyproject.toml", "package.json": "package.json", "none": None}.get(
            self.version, self.version)


def test_semver_parses_bumps_and_orders():
    v = V.SemVer.parse("0.1.9")
    assert str(v.bump("patch")) == "0.1.10"
    assert str(v.bump("minor")) == "0.2.0"
    assert str(v.bump("major")) == "1.0.0"
    assert V.SemVer.parse("0.1.10") > V.SemVer.parse("0.1.9")
    with pytest.raises(V.VersionError):
        V.SemVer.parse("0.1")
    with pytest.raises(V.VersionError, match="unknown bump"):
        v.bump("micro")


@pytest.mark.parametrize("current,last,changed,breaking,want", [
    ("0.1.5", "0.1.5", False, False, "0.1.5"),   # unchanged: no release
    ("0.1.5", "0.1.5", True, False, "0.1.6"),    # changed: patch
    ("0.1.5", "0.1.5", True, True, "0.2.0"),     # breaking: minor
    ("0.1.7", "0.1.5", True, False, "0.1.7"),    # already moved past the tag by hand
    ("0.1.0", None, True, False, "0.1.0"),       # first release keeps its version
])
def test_the_next_version(current, last, changed, breaking, want):
    got, why = V.next_version(V.SemVer.parse(current), V.SemVer.parse(last) if last else None,
                              changed, breaking)
    assert str(got) == want, why


def _pkg(tmp_path, init_text="__version__ = \"0.1.0\"\n", crlf=False, bom=False):
    root = tmp_path / "pkg"
    (root / "src" / "p").mkdir(parents=True)
    (root / "pyproject.toml").write_text('[project]\nname = "p"\nversion = "0.1.2"\n', encoding="utf-8")
    raw = init_text.replace("\n", "\r\n") if crlf else init_text
    (root / "src" / "p" / "__init__.py").write_bytes((b"\xef\xbb\xbf" if bom else b"") + raw.encode())
    return Pkg("p", "pyproject", also_declares=("src/p/__init__.py",)), root


def test_check_reports_a_declaration_that_disagrees_with_the_record(tmp_path):
    repo, root = _pkg(tmp_path)
    problems = V.check(repo, root)
    assert len(problems) == 1 and "0.1.0" in problems[0] and "0.1.2" in problems[0]


def test_check_is_quiet_when_every_declaration_agrees(tmp_path):
    repo, root = _pkg(tmp_path, init_text='__version__ = "0.1.2"\n')
    assert V.check(repo, root) == []


def test_an_unversioned_package_has_no_record_and_nothing_to_check(tmp_path):
    repo = Pkg("u", "none")
    assert V.read_record(repo, tmp_path) is None and V.check(repo, tmp_path) == []


def test_a_package_json_record_is_read(tmp_path):
    (tmp_path / "package.json").write_text('{"name": "w", "version": "1.2.3"}', encoding="utf-8")
    assert V.read_record(Pkg("w", "package.json"), tmp_path) == V.SemVer(1, 2, 3)


def test_a_missing_version_file_is_named(tmp_path):
    with pytest.raises(V.VersionError, match="pyproject.toml does not exist"):
        V.read_record(Pkg("p", "pyproject"), tmp_path)


def test_write_record_changes_only_the_declaration_and_keeps_line_endings_and_bom(tmp_path):
    repo, root = _pkg(tmp_path, init_text='"""doc"""\n__version__ = "0.1.0"\nX = 1\n', crlf=True, bom=True)
    changed = V.write_record(repo, root, V.SemVer.parse("0.1.3"))
    assert set(changed) == {"pyproject.toml", "src/p/__init__.py"}
    raw = (root / "src" / "p" / "__init__.py").read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")
    assert raw[3:] == b'"""doc"""\r\n__version__ = "0.1.3"\r\nX = 1\r\n'
    assert V.read_record(repo, root) == V.SemVer.parse("0.1.3")
    assert V.check(repo, root) == []


def test_a_file_declaring_two_versions_is_refused(tmp_path):
    repo, root = _pkg(tmp_path, init_text='__version__ = "0.1.2"\n__version__ = "0.1.3"\n')
    with pytest.raises(V.VersionError, match="versions, not 1"):
        V.check(repo, root)
