"""The environment a test install or an acceptance run starts its processes with carries no real
mail sender. The operator's shell may export one (`EMAIL_PROVIDER=gmail`, its address and
credentials); a node takes its mail settings from its own configuration."""
from __future__ import annotations

from typing import Mapping, Optional

#: Variables that name or reach a real mail sender: the provider, the sending address and every
#: provider's credentials. Google sign-in's client stays; its refresh token is a Gmail sender's.
REAL_MAIL_PREFIXES = ("EMAIL_", "PLATFORM_EMAIL_", "GMAIL_", "SMTP_", "SENDGRID_", "RESEND_",
                      "GOOGLE_OAUTH_REFRESH_TOKEN")


def without_real_mail(env: Mapping[str, str], outbox_dir: Optional[str] = None) -> dict[str, str]:
    """`env` without a real mail sender, and `EMAIL_PROVIDER=outbox`: with no `EMAIL_OUTBOX_DIR`
    the outbox counts as not configured and nothing is sent. `outbox_dir`, when given, is the
    node's configured outbox, set as `EMAIL_OUTBOX_DIR`."""
    out = {k: v for k, v in env.items() if not k.startswith(REAL_MAIL_PREFIXES)}
    out["EMAIL_PROVIDER"] = "outbox"
    if outbox_dir:
        out["EMAIL_OUTBOX_DIR"] = str(outbox_dir)
    return out
