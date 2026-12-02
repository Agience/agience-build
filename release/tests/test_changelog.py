"""A changelog entry goes under `## [Unreleased]`, stamping keeps line endings and refuses an empty
entry, only a `### Breaking` heading marks a breaking change, and the working diff leaves the
changelog and the named files out without touching the repository's index."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import changelog as CL  # noqa: E402

ENTRY = "### Changed\n\n- `a` is 2.\n"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True,
                          text=True).stdout


def _repo(tmp_path: Path) -> Path:
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.invalid")
    _git(root, "config", "user.name", "t")
    (root / "a.py").write_text("a = 1\n", encoding="utf-8")
    (root / CL.FILE).write_text(CL.header("r"), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "one")
    return root


def test_an_entry_goes_under_unreleased_above_the_released_ones(tmp_path):
    (tmp_path / CL.FILE).write_text(CL.header("r") + "\n## [0.1.0] - 2026-09-01\n\n- old.\n")
    CL.write_unreleased(tmp_path, ENTRY, "r")
    text = (tmp_path / CL.FILE).read_text()
    assert CL.unreleased(text) == ENTRY.strip() and text.index("`a` is 2") < text.index("## [0.1.0]")
    assert "- old." in text
    assert CL.entry(tmp_path) == ENTRY.strip()


def test_a_file_without_the_section_gets_one_above_the_releases(tmp_path):
    (tmp_path / CL.FILE).write_text("# Changelog\n\n## [0.1.0] - 2026-09-01\n\n- old.\n")
    CL.write_unreleased(tmp_path, ENTRY, "r")
    text = (tmp_path / CL.FILE).read_text()
    assert text.index("## [Unreleased]") < text.index("## [0.1.0]") and CL.unreleased(text) == ENTRY.strip()


def test_no_file_has_no_entry(tmp_path):
    assert CL.entry(tmp_path) == "" and CL.stamp(tmp_path, "0.1.0", "2026-10-09") is False


def test_stamping_keeps_line_endings_and_refuses_an_empty_entry(tmp_path):
    (tmp_path / CL.FILE).write_bytes(CL.header("r").replace("\n", "\r\n").encode())
    assert CL.stamp(tmp_path, "0.1.1", "2026-10-09") is False
    CL.write_unreleased(tmp_path, ENTRY, "r")
    assert CL.stamp(tmp_path, "0.1.1", "2026-10-09") is True
    raw = (tmp_path / CL.FILE).read_bytes()
    assert b"\n" not in raw.replace(b"\r\n", b"") and b"## [0.1.1] - 2026-10-09" in raw


def test_breaking_reads_only_a_breaking_heading():
    assert CL.breaking("### Breaking\n\n- x\n") and not CL.breaking("### Changed\n\n- breaking x\n")


def test_the_working_diff_leaves_out_the_changelog_and_the_excluded_files(tmp_path):
    root = _repo(tmp_path)
    (root / "a.py").write_text("a = 2\n", encoding="utf-8")
    (root / "new.py").write_text("n = 1\n", encoding="utf-8")
    (root / "skip.txt").write_text("s\n", encoding="utf-8")
    CL.write_unreleased(root, ENTRY, "r")
    index_before = _git(root, "ls-files", "--stage")
    stat, diff = CL.working_diff(root, "HEAD", exclude=("skip.txt",))
    assert dict(stat) == {"a.py": 2, "new.py": 1}
    assert "a = 2" in diff and "skip.txt" not in diff and CL.FILE not in diff
    assert _git(root, "ls-files", "--stage") == index_before


def test_the_base_is_the_last_version_tag_else_the_remote_branch_else_head(tmp_path):
    root = _repo(tmp_path)
    assert CL.base_of(root, "main", "origin") == "HEAD"
    _git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    assert CL.base_of(root, "main", "origin") == "refs/remotes/origin/main"
    _git(root, "tag", "v0.1.0")
    assert CL.base_of(root, "main", "origin") == "v0.1.0"
