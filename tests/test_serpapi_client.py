"""Tests for SerpApiClient parameter construction, normalization, retries, and error handling."""

from __future__ import annotations

import json
import logging
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
import requests

from schemas import CabinClass, MultiCityLeg, SortOption, StopsFilter, TripType
from serpapi_client import (
    SerpApiAuthError,
    SerpApiClient,
    SerpApiConnectionError,
    SerpApiRateLimitError,
    SerpApiResponseError,
    SerpApiTimeoutError,
    SerpApiValidationError,
)
from validators import validate_filters, validate_search_criteria


class FakeResponse:
    def __init__(self, status_code: int = 200, json_data: Any = None, raw_text: str = "") -> None:
        self.status_code = status_code
        self._json_data = json_data
        self.text = raw_text

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}", response=self)

    def json(self) -> Any:
        if isinstance(self._json_data, Exception):
            raise self._json_data
        return self._json_data


class FakeSession:
    def __init__(self, outcomes: list[Any]) -> None:
        self._outcomes = list(outcomes)
        self.calls: list[dict[str, Any]] = []

    def get(self, url: str, params: dict[str, Any], timeout: int) -> FakeResponse:
        self.calls.append({"url": url, "params": dict(params), "timeout": timeout})
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def test_build_params_one_way_and_round_trip_and_multi_city() -> None:
    client = SerpApiClient(api_key="test_secret_key_12345")
    filters = validate_filters(
        trip_type=TripType.ROUND_TRIP,
        stops=StopsFilter.NONSTOP,
        sort_by=SortOption.PRICE,
        max_price=15000,
        include_airlines="AI,6E",
        bags=1,
        outbound_times=(6, 18),
        return_times=(12, 23),
        layover_duration=(45, 180),
        exclude_conns="BOM",
        max_duration=420,
        emissions_less_only=True,
        deep_search=True,
    )
    criteria = validate_search_criteria(
        trip_type=TripType.ROUND_TRIP,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        return_date=date(2027, 1, 20),
        adults=2,
        children=1,
        cabin_class=CabinClass.BUSINESS,
        currency="INR",
        filters=filters,
        today=date(2027, 1, 1),
    )
    params = client.build_search_params(criteria)
    assert params["engine"] == "google_flights"
    assert params["type"] == 1
    assert params["currency"] == "INR"
    assert params["outbound_date"] == "2027-01-15"
    assert params["return_date"] == "2027-01-20"
    assert params["include_airlines"] == "AI,6E"
    assert "exclude_airlines" not in params
    assert params["return_times"] == "12,23"
    assert params["emissions"] == 1
    assert params["deep_search"] == "true"

    mc_criteria = validate_search_criteria(
        trip_type=TripType.MULTI_CITY,
        multi_city_legs=[
            MultiCityLeg("MAA", "DEL", date(2027, 1, 15)),
            MultiCityLeg("DEL", "BOM", date(2027, 1, 18)),
        ],
        today=date(2027, 1, 1),
    )
    mc_params = client.build_search_params(mc_criteria)
    assert mc_params["type"] == 3
    parsed_mc = json.loads(mc_params["multi_city_json"])
    assert len(parsed_mc) == 2
    assert parsed_mc[0]["departure_id"] == "MAA"


def test_search_flights_normalizes_multi_segment_layovers_and_insights(
    sample_success_payload: dict[str, Any],
) -> None:
    session = FakeSession([FakeResponse(200, sample_success_payload)])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        currency="INR",
        today=date(2027, 1, 1),
    )

    result = client.search_flights(criteria, correlation_id="cid-001")
    assert result.status == "SUCCESS"
    assert len(result.best_flights) == 1
    assert len(result.other_flights) == 2

    best = result.best_flights[0]
    assert best.total_price == Decimal("5499.00")
    assert best.currency == "INR"
    assert best.stops_count == 0
    assert best.segments[0].flight_number == "6E 204"
    assert best.segments[0].departure_terminal == "T1"
    assert best.carbon_emissions is not None
    assert best.carbon_emissions.difference_percent == -15

    connecting = result.other_flights[0]
    assert connecting.stops_count == 1
    assert len(connecting.segments) == 2
    assert len(connecting.layovers) == 1
    assert connecting.layovers[0].airport_code == "HYD"
    assert connecting.layovers[0].duration_minutes == 105
    assert connecting.segments[1].often_delayed_by_over_30_min is True

    assert result.price_insights is not None
    assert result.price_insights.lowest_price == Decimal("4899.00")
    assert result.price_insights.typical_price_range == (Decimal("4500.00"), Decimal("6800.00"))
    assert len(result.airports) == 2


def test_search_flights_handles_missing_and_empty_collections() -> None:
    session = FakeSession([FakeResponse(200, {"search_metadata": {"status": "Success"}})])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    result = client.search_flights(criteria)
    assert result.status == "EMPTY"
    assert result.all_itineraries == ()


def test_booking_options_normalization(sample_booking_payload: dict[str, Any]) -> None:
    session = FakeSession([FakeResponse(200, sample_booking_payload)])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    res = client.fetch_booking_options(criteria, "tok_best_nonstop_1234567890")
    assert len(res.options) == 2
    assert res.options[0].provider_name == "IndiGo"
    assert res.options[0].price == Decimal("5499.00")
    assert res.options[0].currency == "INR"
    assert res.options[0].booking_url == "https://www.google.com/travel/clk/f?example=1"
    assert res.options[1].is_split_ticket is True


def test_transient_retry_then_success(sample_success_payload: dict[str, Any]) -> None:
    sleeps: list[float] = []
    session = FakeSession(
        [
            requests.Timeout("timed out"),
            FakeResponse(503, {}),
            FakeResponse(200, sample_success_payload),
        ]
    )
    client = SerpApiClient(
        api_key="test_secret_key_12345",
        max_retries=2,
        session=session,  # type: ignore[arg-type]
        sleep_fn=sleeps.append,
    )
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    res = client.search_flights(criteria)
    assert res.status == "SUCCESS"
    assert len(session.calls) == 3
    assert sleeps == [1.0, 2.0]


def test_no_retry_on_auth_or_client_error_or_bad_json() -> None:
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    # Auth error (401)
    s_auth = FakeSession([FakeResponse(401, {})])
    c_auth = SerpApiClient(api_key="test_secret_key_12345", max_retries=2, session=s_auth, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiAuthError):
        c_auth.search_flights(criteria)
    assert len(s_auth.calls) == 1

    # Invalid JSON
    s_json = FakeSession([FakeResponse(200, ValueError("not json"))])
    c_json = SerpApiClient(api_key="test_secret_key_12345", max_retries=2, session=s_json, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiResponseError):
        c_json.search_flights(criteria)
    assert len(s_json.calls) == 1

    # API-level error field
    s_api_err = FakeSession([FakeResponse(200, {"error": "Unsupported departure_id"})])
    c_api_err = SerpApiClient(api_key="test_secret_key_12345", max_retries=2, session=s_api_err, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiValidationError):
        c_api_err.search_flights(criteria)
    assert len(s_api_err.calls) == 1

    # Rate limit exhausted
    s_rl = FakeSession([FakeResponse(429, {}), FakeResponse(429, {})])
    c_rl = SerpApiClient(api_key="test_secret_key_12345", max_retries=1, session=s_rl, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiRateLimitError):
        c_rl.search_flights(criteria)
    assert len(s_rl.calls) == 2

    # Timeout exhausted & connection error exhausted
    s_to = FakeSession([requests.Timeout("slow")])
    c_to = SerpApiClient(api_key="test_secret_key_12345", max_retries=0, session=s_to, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiTimeoutError):
        c_to.search_flights(criteria)

    s_conn = FakeSession([requests.ConnectionError("dns failure")])
    c_conn = SerpApiClient(api_key="test_secret_key_12345", max_retries=0, session=s_conn, sleep_fn=lambda _: None)  # type: ignore[arg-type]
    with pytest.raises(SerpApiConnectionError):
        c_conn.search_flights(criteria)


def test_secret_never_leaks_into_logs(
    sample_success_payload: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    secret_key = "super_sensitive_api_key_xyz987"
    session = FakeSession([FakeResponse(200, sample_success_payload)])
    client = SerpApiClient(api_key=secret_key, session=session)  # type: ignore[arg-type]
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    with caplog.at_level(logging.INFO):
        client.search_flights(criteria)

    assert secret_key not in caplog.text
