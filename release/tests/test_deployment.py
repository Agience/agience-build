"""The package holds no deployment's settings: the deployment states its settings file, state
folder, lock name and banned words once, and every module that needs one before that raises."""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import deployment as D  # noqa: E402
from platform_release import llm as L  # noqa: E402
from platform_release import testnode as T  # noqa: E402

PACKAGE = Path(D.__file__).resolve().parent


@pytest.fixture
def unconfigured(monkeypatch):
    monkeypatch.setattr(D, "_current", None)
    monkeypatch.delenv("PIPELINE_SETTINGS", raising=False)


@pytest.fixture
def configured(monkeypatch, tmp_path):
    monkeypatch.delenv("PIPELINE_SETTINGS", raising=False)
    dep = D.Deployment(settings=tmp_path / "conf" / "settings.json", state="var/state",
                       lock="busy.lock", banned=("lorem",))
    monkeypatch.setattr(D, "_current", dep)
    return dep


@pytest.mark.parametrize("call", [
    lambda tmp: T.settings_path(),
    lambda tmp: T.own_state(tmp),
    lambda tmp: T.state_dir(tmp, env={}, cfg={}),
    lambda tmp: T.lock_path({}),
    lambda tmp: L.validate_message("routing"),
    lambda tmp: L.fallback_message([("src/a/b.py", 3)]),
])
def test_every_deployment_value_raises_until_the_deployment_is_configured(unconfigured, tmp_path, call):
    with pytest.raises(T.SettingsError, match="no deployment is configured"):
        call(tmp_path)


def test_the_settings_file_from_the_environment_needs_no_configuration(unconfigured, monkeypatch, tmp_path):
    monkeypatch.setenv("PIPELINE_SETTINGS", str(tmp_path / "s.json"))
    assert T.settings_path() == tmp_path / "s.json"


def test_the_configured_deployment_names_the_settings_state_and_lock(configured, tmp_path):
    assert T.settings_path() == configured.settings
    assert T.own_state(tmp_path) == tmp_path / "var" / "state"
    assert T.state_dir(tmp_path, env={}, cfg={}) == tmp_path / "var" / "state"
    assert T.lock_path({}) == configured.settings.parent / "busy.lock"
    assert T.lock_path({}, tmp_path / "other" / "s.json") == tmp_path / "other" / "busy.lock"
    assert T.lock_path({"test_node_lock": str(tmp_path / "x.lock")}) == tmp_path / "x.lock"


def test_the_deployment_s_banned_words_are_the_only_banned_words(configured, monkeypatch):
    assert any("banned word" in p for p in L.validate_message("lorem routing"))
    monkeypatch.setattr(D, "_current", D.Deployment(settings=configured.settings, state="s", lock="l"))
    assert L.validate_message("lorem routing") == []


@pytest.mark.parametrize("field", ["settings", "state", "lock"])
def test_a_deployment_names_every_one_of_its_settings(field):
    values = {"settings": Path("s.json"), "state": "state", "lock": "l.lock", field: " "}
    with pytest.raises(D.SettingsError):
        D.Deployment(**values)


def test_no_module_names_a_settings_file_state_folder_or_lock_of_a_deployment():
    names = re.compile(r"\.agience|pipeline\.json|releases[/\\\"', ]+pipeline|test-node\.lock|node\.env|"
                       r"agency|\bhonest|\bbites?\b")
    found = [f"{p.name}:{n}: {line.strip()}" for p in sorted(PACKAGE.glob("*.py"))
             for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if names.search(line)]
    assert found == []
