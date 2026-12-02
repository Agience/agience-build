"""A test or acceptance environment carries no real mail sender: every sender variable goes, the
provider is the outbox, and the outbox directory is set only when one is given."""

from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import platform_release  # noqa: E402
from platform_release import mail as M  # noqa: E402


def test_drops_every_sender_variable_and_keeps_the_rest():
    env = {"EMAIL_PROVIDER": "gmail", "EMAIL_FROM": "a", "PLATFORM_EMAIL_FROM": "b", "GMAIL_USER": "c",
           "SMTP_HOST": "d", "SENDGRID_API_KEY": "e", "RESEND_API_KEY": "f", "GOOGLE_OAUTH_REFRESH_TOKEN": "g",
           "GOOGLE_OAUTH_CLIENT_ID": "kept", "PATH": "/bin"}
    out = M.without_real_mail(env)
    assert out == {"GOOGLE_OAUTH_CLIENT_ID": "kept", "PATH": "/bin", "EMAIL_PROVIDER": "outbox"}
    assert env["EMAIL_PROVIDER"] == "gmail"


def test_outbox_dir_is_set_only_when_given():
    assert "EMAIL_OUTBOX_DIR" not in M.without_real_mail({"EMAIL_OUTBOX_DIR": "/old"})
    assert M.without_real_mail({}, "/node/outbox")["EMAIL_OUTBOX_DIR"] == "/node/outbox"


def test_the_package_carries_a_calendar_version():
    assert re.fullmatch(r"\d{4}\.\d{1,2}\.\d+", platform_release.__version__)
