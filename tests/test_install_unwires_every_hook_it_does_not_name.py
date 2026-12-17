"""--install leaves no retired hook wired (B-9117): every user settings entry that runs a script from
~/.claude/hooks/ other than install_agent_env.WIRED is removed, and an installed hook the repo no longer holds
is deleted."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import install_agent_env as env  # noqa: E402


def test_settings_entries_running_unnamed_hook_scripts_are_removed_and_others_kept(tmp_path):
    s = tmp_path / "settings.json"
    board = {"type": "command", "command": "python C:/u/bin/board.py sessions listen-hook"}
    s.write_text(json.dumps({"model": "x", "hooks": {
        "PostToolUse": [{"matcher": "Write|Edit", "hooks": [{"type": "command",
                                                             "command": 'python "C:/u/.claude/hooks/store_file.py"'}]}],
        "Stop": [{"hooks": [{"type": "command", "command": "python C:\\u\\.claude\\hooks\\archive_transcript.py"},
                            board]}]}}), encoding="utf-8")
    assert env.unwire(s) == ["PostToolUse: store_file.py", "Stop: archive_transcript.py"]
    got = json.loads(s.read_text(encoding="utf-8"))
    assert got == {"model": "x", "hooks": {"Stop": [{"hooks": [board]}]}}
    assert env.unwire(s) == [], "a second install removes nothing"


def test_an_installed_hook_the_repo_no_longer_holds_is_removed(tmp_path, monkeypatch):
    root, home = tmp_path / "build", tmp_path / "claude"
    (root / "hooks").mkdir(parents=True)
    (root / "hooks" / "kept.py").write_text("x = 1\n", encoding="utf-8")
    (home / "hooks").mkdir(parents=True)
    (home / "hooks" / "store_file.py").write_text("old\n", encoding="utf-8")
    monkeypatch.setattr(env, "HOME_CLAUDE", home)
    assert env.install(root) == 0
    assert sorted(p.name for p in (home / "hooks").glob("*.py")) == ["kept.py"]
