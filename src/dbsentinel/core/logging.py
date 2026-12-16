"""Structured JSON logging with a redaction filter (NFR-009, Security > Secrets).

The redactor is a second guard: code must never log secrets in the first place.
"""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from typing import Any

import structlog

_DSN_PASSWORD = re.compile(r"(?P<scheme>[a-z][a-z0-9+.-]*://)(?P<user>[^:/@\s]+):[^@/\s]+@", re.I)
_KEY_VALUE = re.compile(
    r"(?P<key>password|passwd|pwd|secret|api[_-]?key|token)(?P<sep>\s*[=:]\s*)(?P<val>[^\s,;]+)",
    re.I,
)
_SENSITIVE_KEYS = {"password", "secret", "api_key", "token", "dsn", "authorization"}
REDACTED = "***"


def redact(text: str) -> str:
    """Mask passwords in DSNs and key=value pairs."""
    text = _DSN_PASSWORD.sub(lambda m: f"{m['scheme']}{m['user']}:{REDACTED}@", text)
    return _KEY_VALUE.sub(lambda m: f"{m['key']}{m['sep']}{REDACTED}", text)


def redact_processor(
    _logger: Any, _method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    for key, value in list(event_dict.items()):
        if key.lower() in _SENSITIVE_KEYS:
            event_dict[key] = REDACTED
        elif isinstance(value, str):
            event_dict[key] = redact(value)
    return event_dict


def configure_logging(level: int = logging.INFO) -> None:
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
    )
