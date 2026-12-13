"""Integration tests for MySQL/SQLite repository persistence, service caching, sorting, and comparison."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from analytics_service import summarize_observed_fares
from cache import TTLCache
from flight_service import (
    FlightSearchService,
    RateLimitExceededError,
    build_comparison_rows,
    filter_and_sort_itineraries,
)
from repository import FlightRepository
from schemas import SortOption, TripType
from serpapi_client import SerpApiClient
from tests.test_serpapi_client import FakeResponse, FakeSession
from validators import validate_search_criteria


def test_service_persists_multi_segment_itineraries_and_uses_cache(
    sample_success_payload: dict[str, Any],
    in_memory_repository: FlightRepository,
) -> None:
    session = FakeSession([FakeResponse(200, sample_success_payload)])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    service = FlightSearchService(
        client=client,
        repository=in_memory_repository,
        search_cache=TTLCache(ttl_seconds=600),
    )
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        currency="INR",
        today=date(2027, 1, 1),
    )

    first = service.execute_search(criteria)
    assert first.status == "SUCCESS"
    assert first.from_cache is False
    assert first.search_id is not None
    assert len(session.calls) == 1

    # Second identical search hits cache instead of calling SerpAPI again
    second = service.execute_search(criteria)
    assert second.from_cache is True
    assert len(session.calls) == 1

    # Verify DB persisted parent search + 3 itineraries + segments + layovers
    header, loaded = in_memory_repository.load_search_itineraries(first.search_id)
    assert header is not None
    assert header["currency"] == "INR"
    assert header["result_count"] == 3
    assert len(loaded) == 3
    assert len(loaded[1].segments) == 2
    assert len(loaded[1].layovers) == 1
    assert loaded[1].layovers[0].airport_code == "HYD"

    metrics = in_memory_repository.get_operational_metrics()
    assert metrics["total_calls"] == 2
    assert metrics["cache_hits"] == 1
    assert metrics["cache_hit_rate_pct"] == 50.0


def test_empty_search_persists_header_with_zero_itineraries(
    in_memory_repository: FlightRepository,
) -> None:
    session = FakeSession([FakeResponse(200, {"best_flights": [], "other_flights": []})])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    service = FlightSearchService(client=client, repository=in_memory_repository)
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    res = service.execute_search(criteria)
    assert res.status == "EMPTY"
    assert res.search_id is not None
    header, itins = in_memory_repository.load_search_itineraries(res.search_id)
    assert header is not None
    assert header["status"] == "EMPTY"
    assert itins == []


def test_booking_options_persisted_and_cached(
    sample_success_payload: dict[str, Any],
    sample_booking_payload: dict[str, Any],
    in_memory_repository: FlightRepository,
) -> None:
    session = FakeSession(
        [
            FakeResponse(200, sample_success_payload),
            FakeResponse(200, sample_booking_payload),
        ]
    )
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    service = FlightSearchService(client=client, repository=in_memory_repository)
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    search_res = service.execute_search(criteria)
    target_itin = search_res.best_flights[0]

    booking_res = service.lookup_booking_options(
        criteria, target_itin, search_id=search_res.search_id
    )
    assert len(booking_res.options) == 2
    assert booking_res.from_cache is False

    booking_cached = service.lookup_booking_options(
        criteria, target_itin, search_id=search_res.search_id
    )
    assert booking_cached.from_cache is True
    assert len(session.calls) == 2


def test_sorting_filtering_and_three_itinerary_comparison(
    sample_success_payload: dict[str, Any],
) -> None:
    session = FakeSession([FakeResponse(200, sample_success_payload)])
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )
    res = client.search_flights(criteria)

    by_price = filter_and_sort_itineraries(res.all_itineraries, sort_by=SortOption.PRICE)
    assert [i.total_price for i in by_price] == [
        Decimal("4899.00"),
        Decimal("5199.00"),
        Decimal("5499.00"),
    ]

    by_duration = filter_and_sort_itineraries(res.all_itineraries, sort_by=SortOption.DURATION)
    assert [i.total_duration_minutes for i in by_duration] == [170, 325, 360]

    nonstop_only = filter_and_sort_itineraries(res.all_itineraries, max_stops=0)
    assert len(nonstop_only) == 1

    comparison = build_comparison_rows(res.all_itineraries)
    assert len(comparison) == 3
    assert comparison[1]["Layovers"] == "HYD (105m)"


def test_price_watch_rate_limit_and_retention_cleanup(
    sample_success_payload: dict[str, Any],
    in_memory_repository: FlightRepository,
) -> None:
    session = FakeSession(
        [
            FakeResponse(200, sample_success_payload),
            FakeResponse(200, sample_success_payload),
        ]
    )
    client = SerpApiClient(api_key="test_secret_key_12345", session=session)  # type: ignore[arg-type]
    service = FlightSearchService(
        client=client,
        repository=in_memory_repository,
        max_watch_checks_per_hour=1,
    )
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        today=date(2027, 1, 1),
    )

    watch_id = in_memory_repository.create_price_watch(
        origin="MAA",
        destination="DEL",
        outbound_date=date(2027, 1, 15),
        return_date=None,
        trip_type=2,
        cabin_class=1,
        currency="INR",
        target_price=Decimal("5000.00"),
    )

    now = datetime(2027, 1, 1, 10, 0, tzinfo=timezone.utc)
    outcome = service.check_price_watch(
        watch_id=watch_id,
        criteria=criteria,
        target_price=Decimal("5000.00"),
        now_utc=now,
    )
    assert outcome["lowest_observed"] == Decimal("4899.00")
    assert outcome["alert_triggered"] is True

    with pytest.raises(RateLimitExceededError):
        service.check_price_watch(
            watch_id=watch_id,
            criteria=criteria,
            target_price=Decimal("5000.00"),
            now_utc=now + timedelta(minutes=10),
        )

    observations = in_memory_repository.get_fare_observations(origin="MAA", destination="DEL")
    summary = summarize_observed_fares(observations)
    assert summary["min_price"] == Decimal("4899.00")
    assert "not predictive" in summary["note"].lower()

    # Retention cleanup with future reference date deletes expired records
    purged = in_memory_repository.purge_expired_records(
        search_retention_days=1,
        audit_retention_days=1,
        now_utc=datetime.now(timezone.utc) + timedelta(days=5),
    )
    assert purged["deleted_searches"] >= 1
    assert purged["deleted_audits"] >= 1
