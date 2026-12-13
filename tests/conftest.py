"""Pytest configuration and shared fixtures."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from repository import FlightRepository, build_engine


@pytest.fixture
def fixtures_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures"


@pytest.fixture
def sample_success_payload(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "serpapi_success_inr.json").read_text(encoding="utf-8"))


@pytest.fixture
def sample_booking_payload(fixtures_dir: Path) -> dict[str, Any]:
    return json.loads((fixtures_dir / "serpapi_booking_options.json").read_text(encoding="utf-8"))


@pytest.fixture
def in_memory_repository() -> FlightRepository:
    engine = build_engine("sqlite:///:memory:")
    repo = FlightRepository(engine)
    repo.create_schema()
    return repo
