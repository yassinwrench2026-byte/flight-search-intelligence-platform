"""Tests for configuration loading, logging redaction, and user authentication."""

from __future__ import annotations

from pathlib import Path

import pytest

from auth_service import AuthError, AuthService, hash_password, verify_password
from config import ConfigurationError, load_config
from logging_config import redact_mapping, redact_text
from repository import FlightRepository


def test_load_config_defaults_and_inr(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("SERPAPI_API_KEY=demo_key_abc\nDB_USER=flight_app_user\n", encoding="utf-8")

    cfg = load_config(
        env_file=env_file,
        override_env={"DEFAULT_CURRENCY": "INR"},
        include_streamlit_secrets=False,
    )
    assert cfg.default_currency == "INR"
    assert cfg.default_hl == "en"
    assert cfg.default_gl == "in"
    assert cfg.has_serpapi_key is True
    assert "demo_key_abc" not in cfg.masked_database_target()


def test_load_config_rejects_insecure_url(tmp_path: Path) -> None:
    with pytest.raises(ConfigurationError, match="HTTPS"):
        load_config(
            env_file=tmp_path / "missing.env",
            override_env={"SERPAPI_BASE_URL": "http://serpapi.com/search.json"},
            include_streamlit_secrets=False,
        )


def test_logging_redacts_secrets() -> None:
    raw = "GET https://serpapi.com/search.json?api_key=real_secret_123 mysql+pymysql://user:pw123@localhost/db"
    cleaned = redact_text(raw)
    assert "real_secret_123" not in cleaned
    assert "pw123" not in cleaned

    mapped = redact_mapping({"api_key": "abc", "origin": "MAA", "nested": {"password": "xyz"}})
    assert mapped["api_key"] == "[REDACTED]"
    assert mapped["nested"]["password"] == "[REDACTED]"
    assert mapped["origin"] == "MAA"


def test_auth_service_scrypt_register_and_login(in_memory_repository: FlightRepository) -> None:
    pw_hash = hash_password("StrongPass123!")
    assert verify_password("StrongPass123!", pw_hash) is True
    assert verify_password("WrongPass!", pw_hash) is False

    auth = AuthService(in_memory_repository)
    uid = auth.register_user(
        username="flight_tester",
        email="tester@example.com",
        password="StrongPass123!",
    )
    assert uid > 0

    user = auth.authenticate(username="flight_tester", password="StrongPass123!")
    assert user["username"] == "flight_tester"

    with pytest.raises(AuthError):
        auth.authenticate(username="flight_tester", password="Incorrect")
