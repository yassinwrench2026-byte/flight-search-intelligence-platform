"""SerpAPI Google Flights client, error mapping, retries, and response normalization."""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

import requests

from logging_config import get_logger, redact_mapping, redact_text
from schemas import (
    AirportMetadata,
    BookingOption,
    BookingOptionsResponse,
    CarbonEmissions,
    FlightSearchCriteria,
    FlightSearchResponse,
    FlightSegment,
    LayoverInfo,
    NormalizedItinerary,
    PriceInsights,
    SortOption,
    StopsFilter,
    TripType,
)
from validators import validate_opaque_token

logger = get_logger("serpapi_client")

TRANSIENT_HTTP_STATUSES = frozenset({429, 500, 502, 503, 504})


class SerpApiError(RuntimeError):
    """Base exception for categorized SerpAPI failures."""

    def __init__(
        self,
        message: str,
        *,
        status_category: str,
        http_status: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_category = status_category
        self.http_status = http_status
        self.retryable = retryable


class SerpApiAuthError(SerpApiError):
    """Invalid or missing SerpAPI credentials."""


class SerpApiRateLimitError(SerpApiError):
    """SerpAPI quota exceeded or HTTP 429 rate-limit response."""


class SerpApiValidationError(SerpApiError):
    """SerpAPI rejected request parameters (HTTP 4xx / API error)."""


class SerpApiTimeoutError(SerpApiError):
    """HTTP timeout talking to SerpAPI."""


class SerpApiConnectionError(SerpApiError):
    """Network connectivity failure talking to SerpAPI."""


class SerpApiResponseError(SerpApiError):
    """Malformed JSON or unexpected SerpAPI payload structure."""


def _parse_decimal(value: Any) -> Decimal | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        return value.quantize(Decimal("0.01"))
    if isinstance(value, (int, float)):
        return Decimal(str(value)).quantize(Decimal("0.01"))
    if isinstance(value, str):
        cleaned = value.replace(",", "").strip()
        for symbol in ("₹", "$", "€", "£", "INR", "USD", "EUR", "GBP"):
            cleaned = cleaned.replace(symbol, "").strip()
        if not cleaned:
            return None
        try:
            return Decimal(cleaned).quantize(Decimal("0.01"))
        except InvalidOperation:
            return None
    return None


def _parse_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_datetime_text(text: Any) -> tuple[str | None, datetime | None]:
    if not text:
        return None, None
    raw = str(text).strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M"):
        try:
            return raw, datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return raw, None


def _extract_airport_meta(payload: dict[str, Any]) -> tuple[AirportMetadata, ...]:
    airports_block = payload.get("airports")
    if not isinstance(airports_block, list):
        return ()

    collected: dict[str, AirportMetadata] = {}
    for entry in airports_block:
        if not isinstance(entry, dict):
            continue
        for direction in ("departure", "arrival"):
            items = entry.get(direction)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                airport_obj = item.get("airport") if isinstance(item.get("airport"), dict) else {}
                code = str(airport_obj.get("id") or "").strip().upper()
                if not code:
                    continue
                name = airport_obj.get("name")
                city = item.get("city")
                country = item.get("country")
                country_code = str(country).strip().upper()[:2] if country and len(str(country).strip()) == 2 else None
                collected[code] = AirportMetadata(
                    iata_code=code,
                    airport_name=str(name) if name else None,
                    city=str(city) if city else None,
                    country_code=country_code,
                )
    return tuple(collected.values())


def _extract_price_insights(payload: dict[str, Any], currency: str) -> PriceInsights | None:
    raw = payload.get("price_insights")
    if not isinstance(raw, dict):
        return None

    typical_range: tuple[Decimal, Decimal] | None = None
    raw_range = raw.get("typical_price_range")
    if isinstance(raw_range, list) and len(raw_range) == 2:
        low = _parse_decimal(raw_range[0])
        high = _parse_decimal(raw_range[1])
        if low is not None and high is not None:
            typical_range = (low, high)

    history: list[tuple[int, Decimal]] = []
    raw_history = raw.get("price_history")
    if isinstance(raw_history, list):
        for point in raw_history:
            if isinstance(point, (list, tuple)) and len(point) >= 2:
                ts = _parse_int(point[0])
                price = _parse_decimal(point[1])
                if ts is not None and price is not None:
                    history.append((ts, price))

    return PriceInsights(
        lowest_price=_parse_decimal(raw.get("lowest_price")),
        currency=currency,
        price_level=str(raw["price_level"]) if raw.get("price_level") else None,
        typical_price_range=typical_range,
        price_history=tuple(history),
    )


def _normalize_segment(seg_dict: dict[str, Any], order: int) -> FlightSegment:
    dep_obj = seg_dict.get("departure_airport") if isinstance(seg_dict.get("departure_airport"), dict) else {}
    arr_obj = seg_dict.get("arrival_airport") if isinstance(seg_dict.get("arrival_airport"), dict) else {}

    dep_text, dep_dt = _parse_datetime_text(dep_obj.get("time"))
    arr_text, arr_dt = _parse_datetime_text(arr_obj.get("time"))

    sold_by = seg_dict.get("ticket_also_sold_by")
    sold_by_tuple = tuple(str(x) for x in sold_by) if isinstance(sold_by, list) else ()
    extensions = seg_dict.get("extensions")
    ext_tuple = tuple(str(x) for x in extensions) if isinstance(extensions, list) else ()

    return FlightSegment(
        segment_order=order,
        airline=str(seg_dict.get("airline") or "Unknown"),
        flight_number=str(seg_dict["flight_number"]) if seg_dict.get("flight_number") else None,
        departure_airport_code=str(dep_obj.get("id") or "UNK").upper(),
        departure_airport_name=str(dep_obj["name"]) if dep_obj.get("name") else None,
        departure_time_text=dep_text,
        departure_datetime=dep_dt,
        departure_terminal=str(dep_obj["terminal"]) if dep_obj.get("terminal") else None,
        arrival_airport_code=str(arr_obj.get("id") or "UNK").upper(),
        arrival_airport_name=str(arr_obj["name"]) if arr_obj.get("name") else None,
        arrival_time_text=arr_text,
        arrival_datetime=arr_dt,
        arrival_terminal=str(arr_obj["terminal"]) if arr_obj.get("terminal") else None,
        duration_minutes=_parse_int(seg_dict.get("duration")),
        airplane=str(seg_dict["airplane"]) if seg_dict.get("airplane") else None,
        legroom=str(seg_dict["legroom"]) if seg_dict.get("legroom") else None,
        travel_class=str(seg_dict["travel_class"]) if seg_dict.get("travel_class") else None,
        airline_logo=str(seg_dict["airline_logo"]) if seg_dict.get("airline_logo") else None,
        ticket_also_sold_by=sold_by_tuple,
        overnight=bool(seg_dict.get("overnight", False)),
        often_delayed_by_over_30_min=bool(seg_dict.get("often_delayed_by_over_30_min", False)),
        extensions=ext_tuple,
    )


def _normalize_layovers(raw_layovers: Any) -> tuple[LayoverInfo, ...]:
    if not isinstance(raw_layovers, list):
        return ()
    results: list[LayoverInfo] = []
    for idx, item in enumerate(raw_layovers, start=1):
        if not isinstance(item, dict):
            continue
        code = str(item.get("id") or "UNK").strip().upper()
        results.append(
            LayoverInfo(
                after_segment_order=idx,
                airport_code=code,
                airport_name=str(item["name"]) if item.get("name") else None,
                duration_minutes=_parse_int(item.get("duration")),
                overnight=bool(item.get("overnight", False)),
            )
        )
    return tuple(results)


def _compute_itinerary_key(
    result_group: str,
    segments: tuple[FlightSegment, ...],
    total_price: Decimal | None,
    currency: str,
) -> str:
    signature = {
        "group": result_group,
        "currency": currency,
        "price": str(total_price) if total_price is not None else None,
        "segments": [
            {
                "order": s.segment_order,
                "flight": s.flight_number,
                "airline": s.airline,
                "dep": s.departure_airport_code,
                "dep_time": s.departure_time_text,
                "arr": s.arrival_airport_code,
                "arr_time": s.arrival_time_text,
            }
            for s in segments
        ],
    }
    encoded = json.dumps(signature, sort_keys=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()[:32]


def _normalize_itinerary(
    raw_itin: dict[str, Any],
    *,
    result_group: str,
    currency: str,
) -> NormalizedItinerary | None:
    raw_segments = raw_itin.get("flights")
    if not isinstance(raw_segments, list) or not raw_segments:
        return None

    segments = tuple(
        _normalize_segment(seg, order=idx)
        for idx, seg in enumerate(raw_segments, start=1)
        if isinstance(seg, dict)
    )
    if not segments:
        return None

    layovers = _normalize_layovers(raw_itin.get("layovers"))
    stops_count = len(layovers) if layovers else max(0, len(segments) - 1)

    airlines_deduped: list[str] = []
    for seg in segments:
        if seg.airline not in airlines_deduped:
            airlines_deduped.append(seg.airline)

    emissions_raw = raw_itin.get("carbon_emissions")
    carbon: CarbonEmissions | None = None
    if isinstance(emissions_raw, dict):
        carbon = CarbonEmissions(
            this_flight_grams=_parse_int(emissions_raw.get("this_flight")),
            typical_for_route_grams=_parse_int(emissions_raw.get("typical_for_this_route")),
            difference_percent=_parse_int(emissions_raw.get("difference_percent")),
        )

    total_price = _parse_decimal(raw_itin.get("price"))
    extensions = raw_itin.get("extensions")
    ext_tuple = tuple(str(x) for x in extensions) if isinstance(extensions, list) else ()

    return NormalizedItinerary(
        itinerary_key=_compute_itinerary_key(result_group, segments, total_price, currency),
        result_group=result_group,
        total_price=total_price,
        currency=currency,
        total_duration_minutes=_parse_int(raw_itin.get("total_duration")),
        stops_count=stops_count,
        airlines=tuple(airlines_deduped),
        segments=segments,
        layovers=layovers,
        carbon_emissions=carbon,
        departure_token=str(raw_itin["departure_token"]) if raw_itin.get("departure_token") else None,
        booking_token=str(raw_itin["booking_token"]) if raw_itin.get("booking_token") else None,
        itinerary_type=str(raw_itin["type"]) if raw_itin.get("type") else None,
        extensions=ext_tuple,
    )


def _normalize_booking_entry(entry: dict[str, Any], currency: str) -> list[BookingOption]:
    """Handle both official nested (`together`/`departing`/`returning`) and flat booking option shapes."""
    options: list[BookingOption] = []

    def _from_ticket_block(block: dict[str, Any], split_ticket: bool) -> BookingOption:
        req_obj = block.get("booking_request") if isinstance(block.get("booking_request"), dict) else {}
        url = req_obj.get("url") or block.get("booking_url")
        post_data = req_obj.get("post_data")
        baggage = block.get("baggage_prices")
        exts = block.get("extensions")
        return BookingOption(
            provider_name=str(block.get("book_with") or block.get("provider") or "Unknown Provider"),
            price=_parse_decimal(block.get("price")),
            currency=currency,
            booking_url=str(url) if url else None,
            option_title=str(block["option_title"]) if block.get("option_title") else None,
            fare_details={
                "marketed_as": block.get("marketed_as"),
                "booking_phone": block.get("booking_phone"),
                "estimated_phone_service_fee": block.get("estimated_phone_service_fee"),
                "type": block.get("type"),
            },
            baggage_prices=tuple(str(b) for b in baggage) if isinstance(baggage, list) else (),
            extensions=tuple(str(e) for e in exts) if isinstance(exts, list) else (),
            post_data=str(post_data) if post_data else None,
            is_split_ticket=split_ticket,
        )

    if isinstance(entry.get("together"), dict):
        options.append(_from_ticket_block(entry["together"], split_ticket=False))
    else:
        matched_split = False
        for key in ("departing", "returning"):
            if isinstance(entry.get(key), dict):
                opt = _from_ticket_block(entry[key], split_ticket=True)
                options.append(
                    BookingOption(
                        provider_name=f"{opt.provider_name} ({key.capitalize()})",
                        price=opt.price,
                        currency=opt.currency,
                        booking_url=opt.booking_url,
                        option_title=opt.option_title,
                        fare_details=opt.fare_details,
                        baggage_prices=opt.baggage_prices,
                        extensions=opt.extensions,
                        post_data=opt.post_data,
                        is_split_ticket=True,
                    )
                )
                matched_split = True
        if not matched_split and ("provider" in entry or "book_with" in entry):
            options.append(_from_ticket_block(entry, split_ticket=False))

    return options


class SerpApiClient:
    """Dedicated HTTP client for SerpAPI Google Flights (`engine=google_flights`)."""

    def __init__(
        self,
        *,
        api_key: str,
        base_url: str = "https://serpapi.com/search.json",
        timeout_seconds: int = 25,
        deep_search_timeout_seconds: int = 45,
        max_retries: int = 2,
        session: requests.Session | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key.strip()
        self.base_url = base_url
        self.timeout_seconds = timeout_seconds
        self.deep_search_timeout_seconds = deep_search_timeout_seconds
        self.max_retries = max(0, int(max_retries))
        self._session = session or requests.Session()
        self._sleep = sleep_fn

    def build_search_params(
        self,
        criteria: FlightSearchCriteria,
        *,
        include_api_key: bool = True,
    ) -> dict[str, Any]:
        """Construct whitelisted SerpAPI parameters from validated search criteria."""
        params: dict[str, Any] = {
            "engine": "google_flights",
            "type": int(criteria.trip_type),
            "currency": criteria.currency,
            "hl": criteria.hl,
            "gl": criteria.gl,
            "travel_class": int(criteria.cabin_class),
            "adults": criteria.passengers.adults,
        }
        if include_api_key:
            params["api_key"] = self._api_key

        if criteria.passengers.children > 0:
            params["children"] = criteria.passengers.children
        if criteria.passengers.infants_in_seat > 0:
            params["infants_in_seat"] = criteria.passengers.infants_in_seat
        if criteria.passengers.infants_on_lap > 0:
            params["infants_on_lap"] = criteria.passengers.infants_on_lap

        if criteria.trip_type == TripType.MULTI_CITY:
            params["multi_city_json"] = json.dumps(
                [
                    {
                        "departure_id": leg.departure_id,
                        "arrival_id": leg.arrival_id,
                        "date": leg.travel_date.isoformat(),
                    }
                    for leg in criteria.multi_city_legs
                ]
            )
        else:
            params["departure_id"] = criteria.origin
            params["arrival_id"] = criteria.destination
            if criteria.outbound_date:
                params["outbound_date"] = criteria.outbound_date.isoformat()
            if criteria.trip_type == TripType.ROUND_TRIP and criteria.return_date:
                params["return_date"] = criteria.return_date.isoformat()

        if criteria.departure_token:
            params["departure_token"] = criteria.departure_token

        filters = criteria.filters
        if filters.stops != StopsFilter.ANY:
            params["stops"] = int(filters.stops)
        if filters.sort_by != SortOption.TOP_FLIGHTS:
            params["sort_by"] = int(filters.sort_by)
        if filters.max_price is not None:
            params["max_price"] = int(filters.max_price)
        if filters.include_airlines:
            params["include_airlines"] = ",".join(filters.include_airlines)
        elif filters.exclude_airlines:
            params["exclude_airlines"] = ",".join(filters.exclude_airlines)
        if filters.bags is not None and filters.bags > 0:
            params["bags"] = filters.bags
        if filters.outbound_times is not None:
            params["outbound_times"] = f"{filters.outbound_times[0]},{filters.outbound_times[1]}"
        if filters.return_times is not None and criteria.trip_type == TripType.ROUND_TRIP:
            params["return_times"] = f"{filters.return_times[0]},{filters.return_times[1]}"
        if filters.layover_duration is not None:
            params["layover_duration"] = (
                f"{filters.layover_duration[0]},{filters.layover_duration[1]}"
            )
        if filters.exclude_conns:
            params["exclude_conns"] = ",".join(filters.exclude_conns)
        if filters.max_duration is not None:
            params["max_duration"] = filters.max_duration
        if filters.emissions_less_only:
            params["emissions"] = 1
        if filters.deep_search:
            params["deep_search"] = "true"

        return params

    def build_booking_params(
        self,
        criteria: FlightSearchCriteria,
        booking_token: str,
        *,
        include_api_key: bool = True,
    ) -> dict[str, Any]:
        """Construct SerpAPI parameters for a booking_token lookup."""
        token = validate_opaque_token(booking_token, "booking_token")
        params: dict[str, Any] = {
            "engine": "google_flights",
            "booking_token": token,
            "currency": criteria.currency,
            "hl": criteria.hl,
            "gl": criteria.gl,
        }
        if criteria.trip_type != TripType.MULTI_CITY:
            params["type"] = int(criteria.trip_type)
            params["departure_id"] = criteria.origin
            params["arrival_id"] = criteria.destination
            if criteria.outbound_date:
                params["outbound_date"] = criteria.outbound_date.isoformat()
            if criteria.trip_type == TripType.ROUND_TRIP and criteria.return_date:
                params["return_date"] = criteria.return_date.isoformat()
        else:
            params["type"] = int(TripType.MULTI_CITY)
            params["multi_city_json"] = json.dumps(
                [
                    {
                        "departure_id": leg.departure_id,
                        "arrival_id": leg.arrival_id,
                        "date": leg.travel_date.isoformat(),
                    }
                    for leg in criteria.multi_city_legs
                ]
            )
        if include_api_key:
            params["api_key"] = self._api_key
        return params

    def _execute_request(
        self,
        params: dict[str, Any],
        *,
        timeout: int,
        correlation_id: str,
        action: str,
    ) -> tuple[dict[str, Any], int]:
        if not self._api_key or self._api_key.startswith("your_"):
            raise SerpApiAuthError(
                "SerpAPI key is missing or still set to a placeholder. Configure SERPAPI_API_KEY.",
                status_category="MISSING_CREDENTIALS",
                retryable=False,
            )

        sanitized_params = redact_mapping(params)
        attempt = 0
        start_time = time.perf_counter()

        while True:
            attempt += 1
            try:
                response = self._session.get(self.base_url, params=params, timeout=timeout)
                status_code = response.status_code
                try:
                    response.raise_for_status()
                except requests.HTTPError as exc:
                    if status_code in (401, 403):
                        raise SerpApiAuthError(
                            "Authentication with SerpAPI failed. Verify your rotated SERPAPI_API_KEY.",
                            status_category="AUTH_ERROR",
                            http_status=status_code,
                            retryable=False,
                        ) from exc
                    if status_code == 429:
                        err = SerpApiRateLimitError(
                            "SerpAPI rate limit or quota reached. Please wait and retry shortly.",
                            status_category="RATE_LIMIT",
                            http_status=429,
                            retryable=True,
                        )
                        if attempt <= self.max_retries:
                            self._sleep(float(2 ** (attempt - 1)))
                            continue
                        raise err from exc
                    if status_code in TRANSIENT_HTTP_STATUSES:
                        err = SerpApiError(
                            f"SerpAPI temporary server error (HTTP {status_code}).",
                            status_category="UPSTREAM_SERVER_ERROR",
                            http_status=status_code,
                            retryable=True,
                        )
                        if attempt <= self.max_retries:
                            self._sleep(float(2 ** (attempt - 1)))
                            continue
                        raise err from exc
                    raise SerpApiValidationError(
                        f"SerpAPI rejected the request (HTTP {status_code}).",
                        status_category="HTTP_CLIENT_ERROR",
                        http_status=status_code,
                        retryable=False,
                    ) from exc

                try:
                    payload = response.json()
                except (ValueError, TypeError) as exc:
                    raise SerpApiResponseError(
                        "SerpAPI returned non-JSON response data.",
                        status_category="INVALID_JSON",
                        http_status=status_code,
                        retryable=False,
                    ) from exc

                if not isinstance(payload, dict):
                    raise SerpApiResponseError(
                        "SerpAPI returned an unexpected response structure.",
                        status_category="UNEXPECTED_SCHEMA",
                        http_status=status_code,
                        retryable=False,
                    )

                if "error" in payload and payload["error"]:
                    api_err = redact_text(str(payload["error"]))
                    lowered = api_err.lower()
                    if "api key" in lowered or "invalid key" in lowered or "unauthorized" in lowered:
                        raise SerpApiAuthError(
                            "SerpAPI rejected the configured API key.",
                            status_category="API_AUTH_ERROR",
                            http_status=status_code,
                            retryable=False,
                        )
                    if "limit" in lowered or "quota" in lowered or "searches left" in lowered:
                        raise SerpApiRateLimitError(
                            f"SerpAPI quota error: {api_err}",
                            status_category="QUOTA_EXCEEDED",
                            http_status=status_code,
                            retryable=False,
                        )
                    raise SerpApiValidationError(
                        f"SerpAPI reported an error: {api_err}",
                        status_category="API_ERROR",
                        http_status=status_code,
                        retryable=False,
                    )

                latency_ms = int((time.perf_counter() - start_time) * 1000)
                logger.info(
                    "SerpAPI call succeeded action=%s params=%s",
                    action,
                    sanitized_params,
                    extra={
                        "correlation_id": correlation_id,
                        "event": action,
                        "outcome": "SUCCESS",
                        "duration_ms": latency_ms,
                    },
                )
                return payload, latency_ms

            except requests.Timeout as exc:
                if attempt <= self.max_retries:
                    self._sleep(float(2 ** (attempt - 1)))
                    continue
                raise SerpApiTimeoutError(
                    "SerpAPI request timed out. Try disabling Deep Search or retrying shortly.",
                    status_category="TIMEOUT",
                    retryable=True,
                ) from exc
            except requests.ConnectionError as exc:
                if attempt <= self.max_retries:
                    self._sleep(float(2 ** (attempt - 1)))
                    continue
                raise SerpApiConnectionError(
                    "Unable to reach SerpAPI due to a network error.",
                    status_category="CONNECTION_ERROR",
                    retryable=True,
                ) from exc
            except SerpApiError:
                raise
            except requests.RequestException as exc:
                raise SerpApiConnectionError(
                    f"HTTP client error communicating with SerpAPI: {redact_text(str(exc))}",
                    status_category="REQUEST_ERROR",
                    retryable=False,
                ) from exc

    def search_flights(
        self,
        criteria: FlightSearchCriteria,
        *,
        correlation_id: str | None = None,
    ) -> FlightSearchResponse:
        """Execute a Google Flights search and return a normalized FlightSearchResponse."""
        cid = correlation_id or uuid.uuid4().hex[:16]
        params = self.build_search_params(criteria, include_api_key=True)
        timeout = (
            self.deep_search_timeout_seconds
            if criteria.filters.deep_search
            else self.timeout_seconds
        )
        payload, latency_ms = self._execute_request(
            params,
            timeout=timeout,
            correlation_id=cid,
            action="flight_search",
        )

        best_raw = payload.get("best_flights")
        other_raw = payload.get("other_flights")
        if best_raw is not None and not isinstance(best_raw, list):
            raise SerpApiResponseError(
                "Unexpected 'best_flights' payload type from SerpAPI.",
                status_category="UNEXPECTED_SCHEMA",
            )
        if other_raw is not None and not isinstance(other_raw, list):
            raise SerpApiResponseError(
                "Unexpected 'other_flights' payload type from SerpAPI.",
                status_category="UNEXPECTED_SCHEMA",
            )

        best_itins = tuple(
            item
            for raw in (best_raw or [])
            if isinstance(raw, dict)
            for item in [_normalize_itinerary(raw, result_group="best_flights", currency=criteria.currency)]
            if item is not None
        )
        other_itins = tuple(
            item
            for raw in (other_raw or [])
            if isinstance(raw, dict)
            for item in [_normalize_itinerary(raw, result_group="other_flights", currency=criteria.currency)]
            if item is not None
        )

        status = "SUCCESS" if (best_itins or other_itins) else "EMPTY"
        search_metadata = payload.get("search_metadata")
        meta_safe = (
            {
                "id": search_metadata.get("id"),
                "status": search_metadata.get("status"),
                "total_time_taken": search_metadata.get("total_time_taken"),
            }
            if isinstance(search_metadata, dict)
            else {}
        )

        return FlightSearchResponse(
            correlation_id=cid,
            criteria=criteria,
            best_flights=best_itins,
            other_flights=other_itins,
            price_insights=_extract_price_insights(payload, criteria.currency),
            airports=_extract_airport_meta(payload),
            retrieved_at_utc=datetime.now(timezone.utc),
            latency_ms=latency_ms,
            from_cache=False,
            status=status,
            api_metadata=meta_safe,
        )

    def fetch_booking_options(
        self,
        criteria: FlightSearchCriteria,
        booking_token: str,
        *,
        correlation_id: str | None = None,
    ) -> BookingOptionsResponse:
        """Retrieve provider booking options for a previously returned booking_token."""
        cid = correlation_id or uuid.uuid4().hex[:16]
        params = self.build_booking_params(criteria, booking_token, include_api_key=True)
        payload, latency_ms = self._execute_request(
            params,
            timeout=self.timeout_seconds,
            correlation_id=cid,
            action="booking_options",
        )

        raw_options = payload.get("booking_options")
        if raw_options is not None and not isinstance(raw_options, list):
            raise SerpApiResponseError(
                "Unexpected 'booking_options' payload type from SerpAPI.",
                status_category="UNEXPECTED_SCHEMA",
            )

        parsed_options: list[BookingOption] = []
        for entry in raw_options or []:
            if isinstance(entry, dict):
                parsed_options.extend(_normalize_booking_entry(entry, criteria.currency))

        return BookingOptionsResponse(
            correlation_id=cid,
            booking_token=booking_token,
            options=tuple(parsed_options),
            retrieved_at_utc=datetime.now(timezone.utc),
            latency_ms=latency_ms,
            from_cache=False,
            api_metadata={"option_count": len(parsed_options)},
        )
