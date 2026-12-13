"""Structured logging configuration with secret redaction and correlation IDs."""

from __future__ import annotations

import contextvars
import json
import logging
import re
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_correlation_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "correlation_id",
    default="-",
)

_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(r"(api_key\s*[=:]\s*['\"]?)([^'\"&\s,}]+)", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(password\s*[=:]\s*['\"]?)([^'\"&\s,}]+)", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"(mysql\+pymysql://[^:]+:)([^@]+)(@)", re.IGNORECASE),
        r"\1[REDACTED]\3",
    ),
    (
        re.compile(r"(Bearer\s+)([A-Za-z0-9\-._~+/]+=*)", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
    (
        re.compile(r"([?&](?:api_key|token|secret)=)([^&\s]+)", re.IGNORECASE),
        r"\1[REDACTED]",
    ),
)

_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "serpapi_api_key",
        "password",
        "db_password",
        "database_url",
        "secret",
        "session_secret",
        "authorization",
        "token",
        "password_hash",
    }
)


def set_correlation_id(correlation_id: str) -> contextvars.Token[str]:
    """Bind a correlation ID to the current execution context."""
    return _correlation_id_var.set(correlation_id or "-")


def get_correlation_id() -> str:
    """Return the active correlation ID for the current execution context."""
    return _correlation_id_var.get()


def reset_correlation_id(token: contextvars.Token[str]) -> None:
    """Restore the previous correlation ID token."""
    _correlation_id_var.reset(token)


def redact_text(value: str) -> str:
    """Mask potential API keys, passwords, and connection-string secrets in text."""
    redacted = value
    for pattern, replacement in _SECRET_PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted


def redact_mapping(data: Any) -> Any:
    """Recursively redact sensitive keys and secret patterns in dictionaries/lists."""
    if isinstance(data, dict):
        cleaned: dict[str, Any] = {}
        for key, val in data.items():
            if str(key).lower() in _SENSITIVE_KEYS:
                cleaned[str(key)] = "[REDACTED]"
            else:
                cleaned[str(key)] = redact_mapping(val)
        return cleaned
    if isinstance(data, list):
        return [redact_mapping(item) for item in data]
    if isinstance(data, tuple):
        return tuple(redact_mapping(item) for item in data)
    if isinstance(data, str):
        return redact_text(data)
    return data


class RedactingJsonFormatter(logging.Formatter):
    """Emit single-line JSON log records with correlation ID and secret redaction."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "correlation_id": getattr(record, "correlation_id", get_correlation_id()),
            "message": redact_text(record.getMessage()),
        }
        for attr in ("event", "outcome", "duration_ms", "status_category", "search_id"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = redact_mapping(val)

        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, default=str, ensure_ascii=False)


def configure_logging(
    *,
    level: str = "INFO",
    log_to_file: bool = False,
    log_file_path: str = "logs/app.log",
) -> logging.Logger:
    """Configure root application logger idempotently."""
    root_logger = logging.getLogger("flight_platform")
    numeric_level = getattr(logging, level.upper(), logging.INFO)
    root_logger.setLevel(numeric_level)
    root_logger.propagate = False

    # Avoid duplicate handlers across Streamlit script reruns
    if root_logger.handlers:
        return root_logger

    formatter = RedactingJsonFormatter()
    stream_handler = logging.StreamHandler()
    stream_handler.setFormatter(formatter)
    root_logger.addHandler(stream_handler)

    if log_to_file:
        path = Path(log_file_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            path,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        root_logger.addHandler(file_handler)

    return root_logger


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the application namespace."""
    return logging.getLogger(f"flight_platform.{name}")
