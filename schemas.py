"""Typed domain models, enums, and DTOs for the Flight Search Intelligence Platform."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from enum import IntEnum
from typing import Any


class TripType(IntEnum):
    """SerpAPI Google Flights trip type codes."""

    ROUND_TRIP = 1
    ONE_WAY = 2
    MULTI_CITY = 3


class CabinClass(IntEnum):
    """SerpAPI Google Flights travel_class codes."""

    ECONOMY = 1
    PREMIUM_ECONOMY = 2
    BUSINESS = 3
    FIRST = 4


class StopsFilter(IntEnum):
    """SerpAPI Google Flights stops filter codes."""

    ANY = 0
    NONSTOP = 1
    ONE_STOP_OR_FEWER = 2
    TWO_STOPS_OR_FEWER = 3


class SortOption(IntEnum):
    """SerpAPI Google Flights sort_by codes."""

    TOP_FLIGHTS = 1
    PRICE = 2
    DEPARTURE_TIME = 3
    ARRIVAL_TIME = 4
    DURATION = 5
    EMISSIONS = 6


TRIP_TYPE_LABELS: dict[TripType, str] = {
    TripType.ONE_WAY: "One-way",
    TripType.ROUND_TRIP: "Round-trip",
    TripType.MULTI_CITY: "Multi-city",
}

CABIN_CLASS_LABELS: dict[CabinClass, str] = {
    CabinClass.ECONOMY: "Economy",
    CabinClass.PREMIUM_ECONOMY: "Premium Economy",
    CabinClass.BUSINESS: "Business",
    CabinClass.FIRST: "First Class",
}

STOPS_LABELS: dict[StopsFilter, str] = {
    StopsFilter.ANY: "Any number of stops",
    StopsFilter.NONSTOP: "Nonstop only",
    StopsFilter.ONE_STOP_OR_FEWER: "1 stop or fewer",
    StopsFilter.TWO_STOPS_OR_FEWER: "2 stops or fewer",
}

SORT_LABELS: dict[SortOption, str] = {
    SortOption.TOP_FLIGHTS: "Recommended (Top Flights)",
    SortOption.PRICE: "Price (Lowest First)",
    SortOption.DEPARTURE_TIME: "Departure Time",
    SortOption.ARRIVAL_TIME: "Arrival Time",
    SortOption.DURATION: "Duration (Shortest First)",
    SortOption.EMISSIONS: "Carbon Emissions (Lowest First)",
}


@dataclass(frozen=True)
class MultiCityLeg:
    """Single leg definition for multi-city searches."""

    departure_id: str
    arrival_id: str
    travel_date: date


@dataclass(frozen=True)
class PassengerCounts:
    """Passenger composition sent to SerpAPI Google Flights."""

    adults: int = 1
    children: int = 0
    infants_in_seat: int = 0
    infants_on_lap: int = 0

    @property
    def total(self) -> int:
        return self.adults + self.children + self.infants_in_seat + self.infants_on_lap


@dataclass(frozen=True)
class SearchFilters:
    """Optional advanced search filters mapped to SerpAPI parameters."""

    stops: StopsFilter = StopsFilter.ANY
    sort_by: SortOption = SortOption.TOP_FLIGHTS
    max_price: Decimal | None = None
    include_airlines: tuple[str, ...] = ()
    exclude_airlines: tuple[str, ...] = ()
    bags: int | None = None
    outbound_times: tuple[int, int] | None = None
    return_times: tuple[int, int] | None = None
    layover_duration: tuple[int, int] | None = None
    exclude_conns: tuple[str, ...] = ()
    max_duration: int | None = None
    emissions_less_only: bool = False
    deep_search: bool = False


@dataclass(frozen=True)
class FlightSearchCriteria:
    """Validated flight search input criteria."""

    trip_type: TripType
    origin: str = ""
    destination: str = ""
    outbound_date: date | None = None
    return_date: date | None = None
    multi_city_legs: tuple[MultiCityLeg, ...] = ()
    passengers: PassengerCounts = field(default_factory=PassengerCounts)
    cabin_class: CabinClass = CabinClass.ECONOMY
    currency: str = "INR"
    hl: str = "en"
    gl: str = "in"
    filters: SearchFilters = field(default_factory=SearchFilters)
    departure_token: str | None = None

    def route_summary(self) -> str:
        if self.trip_type == TripType.MULTI_CITY and self.multi_city_legs:
            parts = [f"{leg.departure_id}->{leg.arrival_id}" for leg in self.multi_city_legs]
            return " | ".join(parts)
        return f"{self.origin} -> {self.destination}"


@dataclass(frozen=True)
class AirportMetadata:
    """Airport reference metadata extracted from SerpAPI or local directory."""

    iata_code: str
    airport_name: str | None = None
    city: str | None = None
    country_code: str | None = None


@dataclass(frozen=True)
class FlightSegment:
    """Normalized single flight leg inside an itinerary."""

    segment_order: int
    airline: str
    flight_number: str | None
    departure_airport_code: str
    departure_airport_name: str | None
    departure_time_text: str | None
    departure_datetime: datetime | None
    departure_terminal: str | None
    arrival_airport_code: str
    arrival_airport_name: str | None
    arrival_time_text: str | None
    arrival_datetime: datetime | None
    arrival_terminal: str | None
    duration_minutes: int | None
    airplane: str | None = None
    legroom: str | None = None
    travel_class: str | None = None
    airline_logo: str | None = None
    ticket_also_sold_by: tuple[str, ...] = ()
    overnight: bool = False
    often_delayed_by_over_30_min: bool = False
    extensions: tuple[str, ...] = ()


@dataclass(frozen=True)
class LayoverInfo:
    """Normalized connection layover between flight segments."""

    after_segment_order: int
    airport_code: str
    airport_name: str | None
    duration_minutes: int | None
    overnight: bool = False


@dataclass(frozen=True)
class CarbonEmissions:
    """Normalized carbon emission telemetry when returned by SerpAPI."""

    this_flight_grams: int | None = None
    typical_for_route_grams: int | None = None
    difference_percent: int | None = None


@dataclass(frozen=True)
class PriceInsights:
    """Normalized market price context when returned by SerpAPI."""

    lowest_price: Decimal | None = None
    currency: str = "INR"
    price_level: str | None = None
    typical_price_range: tuple[Decimal, Decimal] | None = None
    price_history: tuple[tuple[int, Decimal], ...] = ()


@dataclass(frozen=True)
class NormalizedItinerary:
    """Structured multi-segment flight itinerary."""

    itinerary_key: str
    result_group: str  # "best_flights" | "other_flights"
    total_price: Decimal | None
    currency: str
    total_duration_minutes: int | None
    stops_count: int
    airlines: tuple[str, ...]
    segments: tuple[FlightSegment, ...]
    layovers: tuple[LayoverInfo, ...]
    carbon_emissions: CarbonEmissions | None = None
    departure_token: str | None = None
    booking_token: str | None = None
    itinerary_type: str | None = None
    extensions: tuple[str, ...] = ()

    @property
    def primary_airline(self) -> str:
        return self.airlines[0] if self.airlines else "Unknown"

    @property
    def departure_airport(self) -> str:
        return self.segments[0].departure_airport_code if self.segments else ""

    @property
    def arrival_airport(self) -> str:
        return self.segments[-1].arrival_airport_code if self.segments else ""

    @property
    def departure_time_text(self) -> str | None:
        return self.segments[0].departure_time_text if self.segments else None

    @property
    def arrival_time_text(self) -> str | None:
        return self.segments[-1].arrival_time_text if self.segments else None

    @property
    def departure_datetime(self) -> datetime | None:
        return self.segments[0].departure_datetime if self.segments else None

    @property
    def arrival_datetime(self) -> datetime | None:
        return self.segments[-1].arrival_datetime if self.segments else None

    @property
    def is_direct(self) -> bool:
        return self.stops_count == 0


@dataclass(frozen=True)
class BookingOption:
    """Provider booking option returned by a booking_token lookup."""

    provider_name: str
    price: Decimal | None
    currency: str
    booking_url: str | None
    option_title: str | None = None
    fare_details: dict[str, Any] = field(default_factory=dict)
    baggage_prices: tuple[str, ...] = ()
    extensions: tuple[str, ...] = ()
    post_data: str | None = None
    is_split_ticket: bool = False


@dataclass(frozen=True)
class FlightSearchResponse:
    """Complete normalized flight search result returned by SerpAPI client/service."""

    correlation_id: str
    criteria: FlightSearchCriteria
    best_flights: tuple[NormalizedItinerary, ...]
    other_flights: tuple[NormalizedItinerary, ...]
    price_insights: PriceInsights | None
    airports: tuple[AirportMetadata, ...]
    retrieved_at_utc: datetime
    latency_ms: int
    from_cache: bool = False
    search_id: int | None = None
    status: str = "SUCCESS"  # SUCCESS | EMPTY | ERROR
    api_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def all_itineraries(self) -> tuple[NormalizedItinerary, ...]:
        return self.best_flights + self.other_flights


@dataclass(frozen=True)
class BookingOptionsResponse:
    """Normalized response for a booking_token lookup."""

    correlation_id: str
    booking_token: str
    options: tuple[BookingOption, ...]
    retrieved_at_utc: datetime
    latency_ms: int
    from_cache: bool = False
    api_metadata: dict[str, Any] = field(default_factory=dict)
