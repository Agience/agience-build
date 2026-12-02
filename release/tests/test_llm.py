"""The release's commit messages: the style rules, the message from the changelog entry, the
diff-stat fallback, and the ledger that records and replays them. No test reaches a model: the
writer is a fake that answers from a queue."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from platform_release import deployment as D  # noqa: E402
from platform_release import llm as L  # noqa: E402


@pytest.fixture(autouse=True)
def deployment(monkeypatch, tmp_path):
    """A deployment whose commit messages must not carry `lorem` or `ipsum`."""
    monkeypatch.setattr(D, "_current", D.Deployment(settings=tmp_path / "settings.json", state="state",
                                                    lock="node.lock", banned=("lorem", "ipsums?")))


class FakeWriter:
    """Answers from a queue and records every (system, user) it was asked."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.asked: list[tuple[str, str]] = []

    def __call__(self, system, user):
        self.asked.append((system, user))
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply, "fake-model"


STAT = [("src/origin/auth.py", 40), ("tests/test_auth.py", 12)]
ENTRY = "### Added\n\n- `origin` confirms an email address before signup completes.\n"


# ── commit messages ──────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("msg,problem", [
    ("", "empty"),
    ("signup confirmation\n\nlonger body", "more than one line"),
    ("x" * 73, "longer than"),
    ("one two three four five", "5 words, more than 4 words"),
    ("fix signup", "defect narration"),
    ("signup bug", "defect narration"),
    ("lorem signup", "banned word"),
    ("signup ipsums", "banned word"),
    ("signup Co-Authored-By x", "attribution"),
    ("written by copilot", "attribution"),
])
def test_a_message_breaking_a_rule_is_rejected(msg, problem):
    assert any(problem in p for p in L.validate_message(msg)), L.validate_message(msg)


@pytest.mark.parametrize("msg", ["signup confirmation", "routing", "vocabulary and authorship"])
def test_a_message_in_style_passes(msg):
    assert L.validate_message(msg) == []


def test_the_message_is_written_from_the_changelog_entry_not_the_diff():
    w = FakeWriter('"signup confirmation."')
    m = L.commit_message(L.Ledger(), w, "agience-origin", ENTRY, STAT, ["readme"])
    assert (m.text, m.source) == ("signup confirmation", "model")
    (system, user), = w.asked
    assert "confirms an email address" in user and "<diff" not in user
    assert "changelog entry" in system


def test_with_no_entry_the_message_is_written_from_the_diff():
    """A repair commit sits under an entry already stamped; its diff is all there is to read."""
    w = FakeWriter("relative scan paths")
    diff = "--- a/t.py\n+++ b/t.py\n-    path.parts\n+    path.relative_to(root).parts\n"
    L.commit_message(L.Ledger(), w, "r", "", STAT, [], diff)
    (_system, user), = w.asked
    assert "relative_to(root)" in user and "<changelog_entry>" not in user
    L.commit_message(L.Ledger(), w2 := FakeWriter("x"), "r", ENTRY, STAT, [], diff)
    assert "<diff>" not in w2.asked[0][1], "an entry, when there is one, is what the message is from"


def test_an_invalid_answer_is_retried_once_with_its_problems_named():
    w = FakeWriter("fix the signup bug", "signup confirmation")
    m = L.commit_message(L.Ledger(), w, "r", ENTRY, STAT, [])
    assert (m.text, m.source) == ("signup confirmation", "model-retry")
    assert "defect narration" in w.asked[1][1]


def test_two_invalid_answers_or_an_error_fall_back_to_the_diff_stat():
    for writer in (FakeWriter("fix the signup bug", "Fixed it.\n\nCo-Authored-By: x"),
                   FakeWriter(RuntimeError("model down"))):
        m = L.commit_message(L.Ledger(), writer, "r", ENTRY, STAT, [])
        assert m.source == "fallback" and m.text == "origin and tests"


def test_the_fallback_always_passes_validation():
    assert L.validate_message(L.fallback_message([])) == []
    assert L.validate_message(L.fallback_message([("fix_bug.py", 3)])) == []


# ── the ledger ───────────────────────────────────────────────────────────────────────────────────

def test_a_rerun_replays_the_recorded_answer_without_asking():
    ledger = L.Ledger()
    L.commit_message(ledger, FakeWriter("signup confirmation"), "r", ENTRY, STAT, [])
    resumed = L.Ledger.from_dict(json.loads(json.dumps(ledger.to_dict())))
    silent = FakeWriter()
    m = L.commit_message(resumed, silent, "r", ENTRY, STAT, [])
    assert m.text == "signup confirmation" and silent.asked == []


def test_every_call_is_recorded_with_its_model():
    ledger = L.Ledger()
    L.commit_message(ledger, FakeWriter("signup"), "r", ENTRY, STAT, [])
    (call,) = ledger.calls
    assert call["model"] == "fake-model" and call["output"] == "signup" and len(call["prompt_sha256"]) == 64


def test_an_old_state_with_a_budget_still_loads():
    assert L.Ledger.from_dict({"budget_usd": 3.0, "spent_usd": 1.2, "calls": [{"x": 1}]}).calls == [{"x": 1}]
