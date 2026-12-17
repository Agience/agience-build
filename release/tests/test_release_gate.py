"""The release gate: the suites a shipping repository reaches, and a gate that fails on a public scan
finding, a settings failure, a version disagreement or a HEAD that moved."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import platform_manifest as M  # noqa: E402
from platform_release import release_gate as G  # noqa: E402

SUITES = {
    "app": {"cmd": ["pytest"], "pythonpath": ["app/src", "lib/src"]},
    "lib": {"cmd": ["pytest"], "pythonpath": ["lib/src"]},
    "site": {"cmd": ["npm", "test"], "pythonpath": []},
    "whole": {"cmd": ["pytest"], "pythonpath": [], "reads": "workspace"},
    "off": {"cmd": [], "pythonpath": ["lib/src"]},
}


def test_a_shipping_repository_reaches_its_own_suite_and_every_importer():
    assert G.suites_for({"lib"}, SUITES) == ["app", "lib", "whole"]
    assert G.suites_for({"site"}, SUITES) == ["site", "whole"]
    assert G.suites_for(set(), SUITES) == []


class _State:
    def __init__(self, repos, committed=True):
        self.repos, self.steps, self._committed, self.saved = repos, {}, committed, 0

    def done(self, step):
        return step == "commit" and self._committed

    def save(self):
        self.saved += 1

    def mark(self, step, **info):
        self.steps[step] = {"done": True, **info}


def _repo(tmp_path, name="r") -> Path:
    root = tmp_path / name
    root.mkdir()
    for args in (["init", "-q"], ["-c", "user.email=a@b", "-c", "user.name=a", "commit", "-q",
                                   "--allow-empty", "-m", "start"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def _gate(tmp_path, *, scan=lambda *a: [], settings=lambda: [], visibility="public", committed=True):
    _repo(tmp_path)
    manifest = M.Manifest("//x", "Org", ("shared",), "main", (M.Repo("r", "r", visibility, "none"),), {})
    st = _State({"r": {"stage": {"base": "HEAD"}}}, committed)
    return st, G.gate_step(st, manifest, tmp_path, suites={"r": {"cmd": ["x"], "pythonpath": []}},
                           scan=scan, settings_failures=settings, out=lambda s: None)


def test_a_clean_release_passes_and_names_the_suites_ci_measures(tmp_path):
    st, failures = _gate(tmp_path)
    assert failures == []
    assert st.steps["gate"]["done"] and st.steps["gate"]["results"]["ci_suites"]["suites"] == ["r"]


def test_a_public_finding_and_a_settings_failure_fail_the_gate(tmp_path):
    seen = []
    st, failures = _gate(tmp_path, scan=lambda repo, root, rec: seen.append((repo.name, rec)) or ["key in a.py"],
                         settings=lambda: ["settings api: missing X"])
    assert seen == [("r", {"stage": {"base": "HEAD"}})]
    assert failures == ["r: key in a.py", "settings api: missing X"]
    assert st.saved == 1 and "done" not in st.steps["gate"]


def test_a_private_repository_is_not_scanned(tmp_path):
    _st, failures = _gate(tmp_path, scan=lambda *a: ["never"], visibility="private")
    assert failures == []


def test_an_uncommitted_release_is_refused(tmp_path):
    with pytest.raises(G.GateError, match="not committed"):
        _gate(tmp_path, committed=False)
