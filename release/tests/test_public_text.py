"""The public-text rules load or refuse, match paths and text outside their allowed globs, find
control characters, and the scan reads a tar and reports in the summary line."""

from __future__ import annotations

import hashlib
import io
import os
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

from platform_release import public_text as PT  # noqa: E402

RULES = "# made-up names only\n\nwidget\twidgetco\nplace\tSomewhere\tdocs/*.md\n"


def _rules(tmp_path, text=RULES) -> str:
    p = tmp_path / "rules.tsv"
    p.write_text(text, encoding="utf-8")
    return str(p)


def _tar(files: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type, info.linkname = tarfile.SYMTYPE, target
            tar.addfile(info)
    return buf.getvalue()


def test_rules_load_skipping_comments_and_blank_lines(tmp_path):
    rules = PT.load(_rules(tmp_path))
    assert [(label, allowed) for label, _p, allowed in rules] == [("widget", ()), ("place", ("docs/*.md",))]


@pytest.mark.parametrize("text,match", [
    ("", "holds no rule"),
    ("only-a-label\n", "not label<TAB>regex"),
    ("bad\t(unclosed\n", "line 1"),
])
def test_bad_rules_are_refused(tmp_path, text, match):
    with pytest.raises(PT.RulesError, match=match):
        PT.load(_rules(tmp_path, text))


def test_no_rules_named_is_refused(monkeypatch):
    monkeypatch.delenv(PT.RULES_ENV, raising=False)
    with pytest.raises(PT.RulesError, match="is not set"):
        PT.load()


def test_a_rule_matches_path_and_text_outside_its_globs(tmp_path):
    rules = PT.load(_rules(tmp_path))
    assert PT.hits("src/a.py", "x\nsee widgetco\n", rules) == ["src/a.py:2: widget (columns 5-12)"]
    assert PT.hits("widgetco/a.py", "", rules) == ["widgetco/a.py: widget (in the path)"]
    assert PT.hits("docs/a.md", "Somewhere", rules) == []
    assert PT.hits("src/a.md", "Somewhere", rules) == ["src/a.md:1: place (columns 1-9)"]


def test_every_match_names_its_line_and_columns_and_never_the_matched_text(tmp_path):
    """A second match of a rule in the same file is reported too, each with its span."""
    rules = PT.load(_rules(tmp_path, "secret thing\tq[u]okka[a-z]*\n"))
    found = PT.hits("a.md", "one quokkas\n\ttwo quokka and quokkaz\n", rules)
    assert found == ["a.md:1: secret thing (columns 5-11)", "a.md:2: secret thing (columns 6-11)",
                     "a.md:2: secret thing (columns 17-23)"]
    assert not any("quokka" in h or "q[u]" in h for h in found), "neither the match nor the pattern is printed"


def test_control_characters_are_found_in_text_and_links_not_in_binaries(tmp_path):
    rules = PT.load(_rules(tmp_path))
    assert PT.file_hits("a.txt", b"ok\tfine\r\n\x07bell\n", rules) == ["a.txt:2: control byte 0x07"]
    assert PT.file_hits("b.bin", b"\xff\x00\x07", rules) == []
    assert PT.file_hits("l", b"t\x01", rules, link=True) == ["l:1: control byte 0x01"]


def test_the_scan_reads_files_and_links_and_reports_its_summary(tmp_path):
    data = _tar({"a.py": b"widgetco\n", "b.py": b"clean\n"}, links={"c": "widgetco"})
    files, found = PT.scan_tar(data, PT.load(_rules(tmp_path)))
    assert files == 3 and found == ["a.py:1: widget (columns 1-8)", "c:1: widget (columns 1-8)"]
    script = HERE / "platform_release" / "public_text.py"
    env = {**os.environ, PT.RULES_ENV: _rules(tmp_path)}
    run = subprocess.run([sys.executable, str(script)], input=data, capture_output=True, env=env)
    out = run.stdout.decode().splitlines()
    assert run.returncode == 1
    assert out[-1] == f"public-text {hashlib.sha256(data).hexdigest()} 3 2"
    clean = _tar({"b.py": b"clean\n"})
    run = subprocess.run([sys.executable, str(script)], input=clean, capture_output=True, env=env)
    assert run.returncode == 0
    run = subprocess.run([sys.executable, str(script)], input=b"not a tar", capture_output=True, env=env)
    assert run.returncode == 2
