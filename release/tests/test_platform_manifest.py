"""The platform manifest: a manifest that is incomplete or contradicts itself is refused at load, and a
release never holds back the deployment's record repository."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import deployment as D  # noqa: E402
from platform_release import platform_manifest as M  # noqa: E402

GOOD = """
[workspace]
shared_base = "//share/git"
github_org = "Org"
remotes = ["shared", "github"]
branch = "main"

[services.api]
kind = "systemd"
unit = "api.service"
env = "api.env"
user = "api"
port = 8100
keys_dir = "/var/lib/api/keys"
data_dirs = ["/var/lib/api/data"]

[services.web]
kind = "static"
root = "/srv/web"
source = "dist"
depends = ["api"]

[[repo]]
name = "record"
path = "record"
visibility = "private"
version = "none"

[[repo]]
name = "api"
path = "api"
visibility = "public"
version = "pyproject"
publish = "pypi:api"
deploys = ["api"]

[[repo]]
name = "web"
path = "web"
visibility = "public"
version = "attr:src/version.ts"
deploys = ["web"]
"""


@pytest.fixture
def record(monkeypatch):
    monkeypatch.setattr(D, "_current", D.Deployment(settings=Path("s.json"), state="state", lock="l.lock",
                                                    record_repo="record"))


def _load(tmp_path, text=GOOD) -> M.Manifest:
    p = tmp_path / "platform.toml"
    p.write_text(text, encoding="utf-8")
    return M.load(p)


def test_a_complete_manifest_loads_in_dependency_order(tmp_path):
    m = _load(tmp_path)
    assert [r.name for r in m.repos] == ["record", "api", "web"]
    assert m.promotion_order() == ["api", "web"]
    assert m.repo("web").version_file == "src/version.ts"
    assert m.repo("api").version_file == "pyproject.toml"
    assert m.repo("api").root(tmp_path) == tmp_path / "api"
    assert [r.name for r in m.repos_deploying("web")] == ["web"]


@pytest.mark.parametrize("old,new,why", [
    ('version = "none"', 'version = "svn"', "version"),
    ('publish = "pypi:api"', 'publish = "cargo:api"', "publish"),
    ('depends = ["api"]', 'depends = ["db"]', "undeclared"),
    ('deploys = ["web"]', 'deploys = ["db"]', "undeclared service"),
    ('user = "api"', 'user = "root"', "root"),
    ('kind = "static"', 'kind = "lambda"', "kind"),
    ('branch = "main"\n', '', "branch"),
])
def test_a_manifest_that_contradicts_itself_is_refused(tmp_path, old, new, why):
    with pytest.raises(M.ManifestError, match=why):
        _load(tmp_path, GOOD.replace(old, new, 1))


def test_a_dependency_cycle_is_refused_at_load(tmp_path):
    text = GOOD.replace('port = 8100', 'port = 8100\ndepends = ["web"]')
    with pytest.raises(M.ManifestError, match="cycle"):
        _load(tmp_path, text)


def test_a_missing_manifest_names_its_path(tmp_path):
    with pytest.raises(M.ManifestError, match="no manifest at"):
        M.load(tmp_path / "absent.toml")


def test_holding_leaves_a_repository_out_but_never_the_record(tmp_path, record):
    m = _load(tmp_path)
    assert [r.name for r in m.holding({"web"}).repos] == ["record", "api"]
    assert m.holding(()) is m
    with pytest.raises(M.ManifestError, match="no repository"):
        m.holding({"db"})
    with pytest.raises(M.ManifestError, match="record holds the release record"):
        m.holding({"record"})


def test_holding_reads_the_configured_deployment(tmp_path, monkeypatch):
    monkeypatch.setattr(D, "_current", None)
    with pytest.raises(D.SettingsError, match="no deployment is configured"):
        _load(tmp_path).holding({"web"})
