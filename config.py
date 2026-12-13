"""Application configuration loader supporting .env, environment variables, and Streamlit secrets."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping
from urllib.parse import quote_plus

try:
    from dotenv import dotenv_values
except ImportError:  # pragma: no cover - fallback when python-dotenv is absent
    dotenv_values = None


class ConfigurationError(ValueError):
    """Raised when required configuration is missing or invalid."""


def _parse_bool(value: str | bool | None, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if value is None or str(value).strip() == "":
        return default
    normalized = str(value).strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"Invalid boolean configuration value: {value!r}")


def _parse_int(value: str | int | None, default: int, *, minimum: int = 0) -> int:
    if value is None or str(value).strip() == "":
        return default
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigurationError(f"Invalid integer configuration value: {value!r}") from exc
    if parsed < minimum:
        raise ConfigurationError(f"Configuration integer {parsed} must be >= {minimum}.")
    return parsed


def _load_dotenv_file(env_path: Path) -> dict[str, str]:
    if not env_path.is_file():
        return {}
    if dotenv_values is not None:
        raw = dotenv_values(env_path)
        return {k: str(v) for k, v in raw.items() if k and v is not None}

    parsed: dict[str, str] = {}
    for line in env_path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, val = stripped.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            parsed[key] = val
    return parsed


def _load_streamlit_secrets() -> dict[str, str]:
    """Read Streamlit secrets safely without requiring an active Streamlit runtime."""
    try:
        import streamlit as st

        secrets_obj = getattr(st, "secrets", None)
        if secrets_obj is None:
            return {}
        return {str(k): str(v) for k, v in dict(secrets_obj).items() if v is not None}
    except Exception:
        return {}


@dataclass(frozen=True)
class AppConfig:
    """Validated runtime settings for the Flight Search Intelligence Platform."""

    serpapi_api_key: str
    serpapi_base_url: str
    serpapi_timeout_seconds: int
    serpapi_deep_search_timeout_seconds: int
    serpapi_max_retries: int

    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str
    database_url: str

    default_currency: str
    default_hl: str
    default_gl: str

    cache_ttl_seconds: int
    max_price_watch_checks_per_hour: int
    search_history_retention_days: int
    raw_audit_retention_days: int

    app_env: str
    log_level: str
    log_to_file: bool
    log_file_path: str
    enable_auth: bool
    session_secret: str

    @property
    def has_serpapi_key(self) -> bool:
        key = self.serpapi_api_key.strip()
        return bool(key and not key.startswith("your_") and key != "replace_me")

    @property
    def has_database_config(self) -> bool:
        if self.database_url.strip():
            return True
        return bool(self.db_host and self.db_name and self.db_user and self.db_password)

    def build_sqlalchemy_url(self) -> str:
        """Return the SQLAlchemy connection URL without exposing credentials in logs."""
        if self.database_url.strip():
            return self.database_url.strip()
        if not self.has_database_config:
            raise ConfigurationError(
                "Database credentials are not configured. Set DATABASE_URL or DB_HOST/DB_NAME/DB_USER/DB_PASSWORD."
            )
        user = quote_plus(self.db_user)
        password = quote_plus(self.db_password)
        return f"mysql+pymysql://{user}:{password}@{self.db_host}:{self.db_port}/{self.db_name}?charset=utf8mb4"

    def masked_database_target(self) -> str:
        """Safe display label for diagnostics and health checks."""
        if self.database_url.strip():
            scheme = self.database_url.split("://", 1)[0]
            tail = self.database_url.split("@")[-1] if "@" in self.database_url else "(configured)"
            return f"{scheme}://***@{tail}"
        return f"mysql+pymysql://{self.db_user or '***'}:***@{self.db_host}:{self.db_port}/{self.db_name}"


def load_config(
    env_file: Path | str | None = None,
    override_env: Mapping[str, str] | None = None,
    include_streamlit_secrets: bool = True,
) -> AppConfig:
    """Load and validate configuration from .env, Streamlit secrets, and environment."""
    resolved_env_path = (
        Path(env_file) if env_file is not None else Path(__file__).resolve().parent / ".env"
    )
    merged: dict[str, str] = {}
    merged.update(_load_dotenv_file(resolved_env_path))
    if include_streamlit_secrets:
        merged.update(_load_streamlit_secrets())
    merged.update({k: v for k, v in os.environ.items() if v != ""})
    if override_env:
        merged.update({k: str(v) for k, v in override_env.items()})

    default_currency = merged.get("DEFAULT_CURRENCY", "INR").strip().upper()
    if len(default_currency) != 3 or not default_currency.isalpha():
        raise ConfigurationError(f"DEFAULT_CURRENCY must be a 3-letter ISO code, got {default_currency!r}")

    default_hl = merged.get("DEFAULT_HL", "en").strip().lower()
    default_gl = merged.get("DEFAULT_GL", "in").strip().lower()

    serpapi_base_url = merged.get("SERPAPI_BASE_URL", "https://serpapi.com/search.json").strip()
    if not serpapi_base_url.startswith("https://"):
        raise ConfigurationError("SERPAPI_BASE_URL must use HTTPS.")

    return AppConfig(
        serpapi_api_key=merged.get("SERPAPI_API_KEY", "").strip(),
        serpapi_base_url=serpapi_base_url,
        serpapi_timeout_seconds=_parse_int(merged.get("SERPAPI_TIMEOUT_SECONDS"), 25, minimum=1),
        serpapi_deep_search_timeout_seconds=_parse_int(
            merged.get("SERPAPI_DEEP_SEARCH_TIMEOUT_SECONDS"), 45, minimum=5
        ),
        serpapi_max_retries=_parse_int(merged.get("SERPAPI_MAX_RETRIES"), 2, minimum=0),
        db_host=merged.get("DB_HOST", "localhost").strip(),
        db_port=_parse_int(merged.get("DB_PORT"), 3306, minimum=1),
        db_name=merged.get("DB_NAME", "flight_intelligence").strip(),
        db_user=merged.get("DB_USER", "").strip(),
        db_password=merged.get("DB_PASSWORD", ""),
        database_url=merged.get("DATABASE_URL", "").strip(),
        default_currency=default_currency,
        default_hl=default_hl,
        default_gl=default_gl,
        cache_ttl_seconds=_parse_int(merged.get("CACHE_TTL_SECONDS"), 600, minimum=0),
        max_price_watch_checks_per_hour=_parse_int(
            merged.get("MAX_PRICE_WATCH_CHECKS_PER_HOUR"), 10, minimum=1
        ),
        search_history_retention_days=_parse_int(
            merged.get("SEARCH_HISTORY_RETENTION_DAYS"), 90, minimum=1
        ),
        raw_audit_retention_days=_parse_int(
            merged.get("RAW_AUDIT_RETENTION_DAYS"), 30, minimum=1
        ),
        app_env=merged.get("APP_ENV", "development").strip().lower(),
        log_level=merged.get("LOG_LEVEL", "INFO").strip().upper(),
        log_to_file=_parse_bool(merged.get("LOG_TO_FILE"), True),
        log_file_path=merged.get("LOG_FILE_PATH", "logs/app.log").strip(),
        enable_auth=_parse_bool(merged.get("ENABLE_AUTH"), False),
        session_secret=merged.get("SESSION_SECRET", "").strip(),
    )
