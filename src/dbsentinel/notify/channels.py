"""Notification channels (FR-ALR-004). Email over SMTP is the only MVP channel (ADR 0010).

Further channels register under the "dbsentinel.channels" entry point.
"""

from __future__ import annotations

import asyncio
import smtplib
from dataclasses import dataclass
from email.message import EmailMessage
from typing import Protocol

from dbsentinel.core.config import SmtpSettings


@dataclass(frozen=True)
class Notification:
    dedup_key: str
    severity: str  # warning, critical
    subject: str
    body: str
    recipients: tuple[str, ...]


class Channel(Protocol):
    name: str

    async def send(self, notification: Notification) -> None: ...


class EmailChannel:
    name = "email"

    def __init__(self, settings: SmtpSettings) -> None:
        self.settings = settings

    def build_message(self, n: Notification) -> EmailMessage:
        msg = EmailMessage()
        msg["From"] = self.settings.sender
        msg["To"] = ", ".join(n.recipients)
        msg["Subject"] = f"[{n.severity.upper()}] {n.subject}"
        msg.set_content(n.body)
        return msg

    def _send_sync(self, msg: EmailMessage) -> None:
        s = self.settings
        with smtplib.SMTP(s.host, s.port, timeout=10) as smtp:
            if s.starttls:
                smtp.starttls()
            if s.username and s.password:
                smtp.login(s.username, s.password.get_secret_value())
            smtp.send_message(msg)

    async def send(self, notification: Notification) -> None:
        await asyncio.to_thread(self._send_sync, self.build_message(notification))
