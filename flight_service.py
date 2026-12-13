"""Business service layer orchestrating validation, caching, API calls, filtering, sorting, and persistence."""

from __future__ import annotations

import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Iterable

from cache import TTLCache
from logging_config import get_logger, reset_correlation_id, set_correlation_id
from repository import FlightRepository, RepositoryError
from schemas import (
    BookingOptionsResponse,
    FlightSearchCriteria,
    FlightSearchResponse,
    NormalizedItinerary,
    SortOption,
)
from serpapi_client import SerpApiClient, SerpApiError

logger = get_logger("flight_service")


class RateLimitExceededError(RuntimeError):
    """Raised when a user-triggered price-watch check exceeds configured hourly limits."""


class FlightSearchService:
    """Coordinates search orchestration, caching, sorting, comparison, and persistence."""

    def __init__(
        self,
        *,
        client: SerpApiClient,
        repository: FlightRepository | None = None,
        search_cache: TTLCache[FlightSearchResponse] | None = None,
        booking_cache: TTLCache[BookingOptionsResponse] | None = None,
        max_watch_checks_per_hour: int = 10,
    ) -> None:
        self.client = client
        self.repository = repository
        self.search_cache = search_cache or TTLCache(ttl_seconds=600)
        self.booking_cache = booking_cache or TTLCache(ttl_seconds=300)
        self.max_watch_checks_per_hour = max(1, int(max_watch_checks_per_hour))
        self._watch_check_timestamps: list[datetime] = []

    def execute_search(
        self,
        criteria: FlightSearchCriteria,
        *,
        bypass_cache: bool = False,
        user_id: int | None = None,
    ) -> FlightSearchResponse:
        """Run a flight search with caching, persistence rules, and audit logging."""
        correlation_id = uuid.uuid4().hex[:16]
        token = set_correlation_id(correlation_id)
        try:
            cache_key = TTLCache.make_key(
                "search",
                self.client.build_search_params(criteria, include_api_key=False),
            )
            if not bypass_cache:
                cached = self.search_cache.get(cache_key)
                if cached is not None:
                    cached_copy = replace(
                        cached,
                        correlation_id=correlation_id,
                        from_cache=True,
                    )
                    self._safe_audit(
                        correlation_id=correlation_id,
                        endpoint_action="flight_search",
                        outcome=cached_copy.status,
                        status_category="CACHE_HIT",
                        latency_ms=0,
                        cache_hit=True,
                        search_id=cached_copy.search_id,
                    )
                    return cached_copy

            response = self.client.search_flights(criteria, correlation_id=correlation_id)
            persisted_id: int | None = None
            if self.repository is not None:
                try:
                    persisted_id = self.repository.persist_search_response(
                        response, user_id=user_id
                    )
                except RepositoryError as exc:
                    logger.error("Persistence error during search: %s", exc)
                    self._safe_audit(
                        correlation_id=correlation_id,
                        endpoint_action="flight_search_db_write",
                        outcome="ERROR",
                        status_category="DB_WRITE_FAILURE",
                        latency_ms=response.latency_ms,
                        error_summary="Failed to persist search results to database.",
                    )

            final_response = replace(response, search_id=persisted_id)
            self._safe_audit(
                correlation_id=correlation_id,
                endpoint_action="flight_search",
                outcome=final_response.status,
                status_category="LIVE_API_OK" if final_response.status == "SUCCESS" else "EMPTY_RESULTS",
                http_status=200,
                latency_ms=final_response.latency_ms,
                cache_hit=False,
                search_id=persisted_id,
            )

            if final_response.status == "SUCCESS":
                self.search_cache.set(cache_key, final_response)
            return final_response

        except SerpApiError as exc:
            self._safe_audit(
                correlation_id=correlation_id,
                endpoint_action="flight_search",
                outcome="ERROR",
                status_category=exc.status_category,
                http_status=exc.http_status,
                latency_ms=0,
                cache_hit=False,
                error_summary=str(exc),
            )
            raise
        finally:
            reset_correlation_id(token)

    def lookup_booking_options(
        self,
        criteria: FlightSearchCriteria,
        itinerary: NormalizedItinerary,
        *,
        search_id: int | None = None,
        bypass_cache: bool = False,
    ) -> BookingOptionsResponse:
        """User-triggered booking-option retrieval for an itinerary with a returned booking_token."""
        if not itinerary.booking_token:
            raise ValueError("Selected itinerary does not include an API booking_token.")

        correlation_id = uuid.uuid4().hex[:16]
        token = set_correlation_id(correlation_id)
        try:
            cache_key = TTLCache.make_key(
                "booking",
                {
                    "token": itinerary.booking_token,
                    "currency": criteria.currency,
                    "hl": criteria.hl,
                    "gl": criteria.gl,
                },
            )
            if not bypass_cache:
                cached = self.booking_cache.get(cache_key)
                if cached is not None:
                    cached_copy = replace(cached, correlation_id=correlation_id, from_cache=True)
                    self._safe_audit(
                        correlation_id=correlation_id,
                        endpoint_action="booking_options",
                        outcome="SUCCESS",
                        status_category="CACHE_HIT",
                        latency_ms=0,
                        cache_hit=True,
                        search_id=search_id,
                    )
                    return cached_copy

            result = self.client.fetch_booking_options(
                criteria,
                itinerary.booking_token,
                correlation_id=correlation_id,
            )
            if self.repository is not None and search_id is not None and result.options:
                try:
                    self.repository.save_booking_options(
                        search_id=search_id,
                        itinerary_key=itinerary.itinerary_key,
                        options=result.options,
                        retrieved_at_utc=result.retrieved_at_utc,
                    )
                except RepositoryError as exc:
                    logger.error("Failed to persist booking options: %s", exc)

            self._safe_audit(
                correlation_id=correlation_id,
                endpoint_action="booking_options",
                outcome="SUCCESS" if result.options else "EMPTY",
                status_category="LIVE_API_OK",
                http_status=200,
                latency_ms=result.latency_ms,
                cache_hit=False,
                search_id=search_id,
            )
            self.booking_cache.set(cache_key, result)
            return result

        except SerpApiError as exc:
            self._safe_audit(
                correlation_id=correlation_id,
                endpoint_action="booking_options",
                outcome="ERROR",
                status_category=exc.status_category,
                http_status=exc.http_status,
                latency_ms=0,
                cache_hit=False,
                search_id=search_id,
                error_summary=str(exc),
            )
            raise
        finally:
            reset_correlation_id(token)

    def check_price_watch(
        self,
        *,
        watch_id: int,
        criteria: FlightSearchCriteria,
        target_price: Decimal,
        now_utc: datetime | None = None,
    ) -> dict[str, object]:
        """Run a rate-limited price check for an active price watch subscription."""
        now = now_utc or datetime.now(timezone.utc)
        cutoff = now - timedelta(hours=1)
        self._watch_check_timestamps = [ts for ts in self._watch_check_timestamps if ts >= cutoff]
        if len(self._watch_check_timestamps) >= self.max_watch_checks_per_hour:
            raise RateLimitExceededError(
                f"Hourly price-watch check limit ({self.max_watch_checks_per_hour}/hr) reached."
            )
        self._watch_check_timestamps.append(now)

        response = self.execute_search(criteria, bypass_cache=True)
        prices = [i.total_price for i in response.all_itineraries if i.total_price is not None]
        lowest_observed = min(prices) if prices else None
        if self.repository is not None:
            self.repository.update_price_watch_check(watch_id, lowest_observed, now)

        alert_triggered = lowest_observed is not None and lowest_observed <= target_price
        return {
            "watch_id": watch_id,
            "lowest_observed": lowest_observed,
            "target_price": target_price,
            "currency": criteria.currency,
            "alert_triggered": alert_triggered,
            "checked_at_utc": now,
        }

    def _safe_audit(self, **kwargs: object) -> None:
        if self.repository is None:
            return
        try:
            self.repository.record_api_audit(**kwargs)  # type: ignore[arg-type]
        except Exception as exc:
            logger.warning("Unable to record audit event: %s", exc)


def filter_and_sort_itineraries(
    itineraries: Iterable[NormalizedItinerary],
    *,
    sort_by: SortOption = SortOption.TOP_FLIGHTS,
    max_stops: int | None = None,
    max_price: Decimal | None = None,
    airline_filter: str | None = None,
    result_group: str | None = None,
    lower_emissions_only: bool = False,
) -> list[NormalizedItinerary]:
    """Apply client-side refinement filters and deterministic sorting without mutating cached results."""
    filtered: list[NormalizedItinerary] = []
    airline_query = (airline_filter or "").strip().lower()

    for itin in itineraries:
        if result_group and itin.result_group != result_group:
            continue
        if max_stops is not None and itin.stops_count > max_stops:
            continue
        if max_price is not None and (itin.total_price is None or itin.total_price > max_price):
            continue
        if airline_query and not any(airline_query in a.lower() for a in itin.airlines):
            continue
        if lower_emissions_only:
            diff = itin.carbon_emissions.difference_percent if itin.carbon_emissions else None
            if diff is None or diff > 0:
                continue
        filtered.append(itin)

    def _sort_key(itin: NormalizedItinerary) -> tuple[int, object]:
        if sort_by == SortOption.PRICE:
            return (0, itin.total_price if itin.total_price is not None else Decimal("999999999"))
        if sort_by == SortOption.DURATION:
            return (0, itin.total_duration_minutes if itin.total_duration_minutes is not None else 999999)
        if sort_by == SortOption.DEPARTURE_TIME:
            return (0, itin.departure_time_text or "9999-99-99 99:99")
        if sort_by == SortOption.ARRIVAL_TIME:
            return (0, itin.arrival_time_text or "9999-99-99 99:99")
        if sort_by == SortOption.EMISSIONS:
            grams = itin.carbon_emissions.this_flight_grams if itin.carbon_emissions else None
            return (0, grams if grams is not None else 999999999)
        # TOP_FLIGHTS: best_flights first, then original price/duration balance
        group_rank = 0 if itin.result_group == "best_flights" else 1
        return (group_rank, itin.total_price if itin.total_price is not None else Decimal("999999999"))

    if sort_by != SortOption.TOP_FLIGHTS:
        return sorted(filtered, key=_sort_key)
    return sorted(filtered, key=lambda item: (0 if item.result_group == "best_flights" else 1))


def build_comparison_rows(itineraries: Iterable[NormalizedItinerary]) -> list[dict[str, object]]:
    """Build structured side-by-side comparison rows for selected itineraries."""
    rows: list[dict[str, object]] = []
    for itin in itineraries:
        leg_summary = " -> ".join(
            [itin.segments[0].departure_airport_code]
            + [seg.arrival_airport_code for seg in itin.segments]
        ) if itin.segments else "-"
        layover_summary = (
            ", ".join(
                f"{lay.airport_code} ({lay.duration_minutes or '?'}m)"
                for lay in itin.layovers
            )
            if itin.layovers
            else "Nonstop"
        )
        flight_numbers = ", ".join(
            seg.flight_number or seg.airline for seg in itin.segments
        )
        emissions_kg = (
            round(itin.carbon_emissions.this_flight_grams / 1000, 1)
            if itin.carbon_emissions and itin.carbon_emissions.this_flight_grams is not None
            else None
        )
        diff_pct = (
            itin.carbon_emissions.difference_percent
            if itin.carbon_emissions
            else None
        )
        rows.append(
            {
                "Key": itin.itinerary_key[:8],
                "Group": "Best Flights" if itin.result_group == "best_flights" else "Other Flights",
                "Airlines": ", ".join(itin.airlines) or "Unknown",
                "Flights": flight_numbers,
                "Route Path": leg_summary,
                "Departure": itin.departure_time_text or "N/A",
                "Arrival": itin.arrival_time_text or "N/A",
                "Total Duration (min)": itin.total_duration_minutes,
                "Stops": itin.stops_count,
                "Layovers": layover_summary,
                "Price": str(itin.total_price) if itin.total_price is not None else "N/A",
                "Currency": itin.currency,
                "CO2 (kg)": emissions_kg if emissions_kg is not None else "Not reported",
                "CO2 vs Typical (%)": f"{diff_pct:+d}%" if diff_pct is not None else "Not reported",
            }
        )
    return rows
