"""Plain-text e-mails through any SMTP server."""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage

from swarm_core.config.settings import Settings


def configured(cfg: Settings) -> bool:
    return bool(cfg.smtp_host and (cfg.smtp_from or cfg.smtp_user))


def send(cfg: Settings, to: str, subject: str, text: str) -> None:
    """Blocking: call it in a thread."""
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = f"Swarm Trading <{cfg.smtp_from or cfg.smtp_user}>", to, subject
    m.set_content(text)
    ctx = ssl.create_default_context()
    if cfg.smtp_port == 465:
        conn: smtplib.SMTP = smtplib.SMTP_SSL(cfg.smtp_host, cfg.smtp_port, timeout=15, context=ctx)
    else:
        conn = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=15)
    with conn:
        if cfg.smtp_port != 465:
            conn.starttls(context=ctx)
        if cfg.smtp_user:
            conn.login(cfg.smtp_user, cfg.smtp_password or "")
        conn.send_message(m)
