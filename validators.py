"""Input validation rules for flight search criteria, filters, and tokens."""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Iterable

from schemas import (
    CabinClass,
    FlightSearchCriteria,
    MultiCityLeg,
    PassengerCounts,
    SearchFilters,
    SortOption,
    StopsFilter,
    TripType,
)

IATA_PATTERN = re.compile(r"^[A-Z]{3}$")
AIRLINE_CODE_PATTERN = re.compile(r"^[A-Z0-9]{2}$")
HL_PATTERN = re.compile(r"^[a-z]{2}(?:-[A-Za-z0-9]{2,4})?$")
GL_PATTERN = re.compile(r"^[a-z]{2}$")

SUPPORTED_CURRENCIES: tuple[str, ...] = (
    "INR",
    "USD",
    "EUR",
    "GBP",
    "AED",
    "SGD",
    "AUD",
    "CAD",
    "JPY",
)

SUPPORTED_LANGUAGES: dict[str, str] = {
    "en": "English",
    "hi": "Hindi",
    "fr": "French",
    "de": "German",
    "es": "Spanish",
    "ar": "Arabic",
    "ja": "Japanese",
}

SUPPORTED_REGIONS: dict[str, str] = {
    "in": "India",
    "us": "United States",
    "gb": "United Kingdom",
    "ae": "United Arab Emirates",
    "sg": "Singapore",
    "au": "Australia",
    "ca": "Canada",
    "de": "Germany",
    "fr": "France",
}


class ValidationError(ValueError):
    """Raised when user search parameters fail domain or API validation."""


def validate_iata_code(code: str, field_name: str = "IATA code") -> str:
    """Validate and normalize a 3-letter uppercase IATA airport code."""
    cleaned = (code or "").strip().upper()
    if not IATA_PATTERN.match(cleaned):
        raise ValidationError(
            f"{field_name} must be a 3-letter uppercase IATA code (e.g., MAA, DEL), got {code!r}."
        )
    return cleaned


def validate_currency(currency: str) -> str:
    """Validate and normalize a 3-letter ISO currency code."""
    cleaned = (currency or "").strip().upper()
    if cleaned not in SUPPORTED_CURRENCIES:
        raise ValidationError(
            f"Unsupported currency {currency!r}. Choose one of: {', '.join(SUPPORTED_CURRENCIES)}."
        )
    return cleaned


def validate_locale(hl: str, gl: str) -> tuple[str, str]:
    """Validate SerpAPI language (hl) and country/region (gl) parameters."""
    cleaned_hl = (hl or "en").strip().lower()
    cleaned_gl = (gl or "in").strip().lower()
    if not HL_PATTERN.match(cleaned_hl):
        raise ValidationError(f"Invalid language code (hl): {hl!r}.")
    if not GL_PATTERN.match(cleaned_gl):
        raise ValidationError(f"Invalid country/region code (gl): {gl!r}.")
    return cleaned_hl, cleaned_gl


def validate_passengers(
    adults: int,
    children: int = 0,
    infants_in_seat: int = 0,
    infants_on_lap: int = 0,
) -> PassengerCounts:
    """Validate passenger composition against aviation and Google Flights rules."""
    counts = PassengerCounts(
        adults=int(adults),
        children=int(children),
        infants_in_seat=int(infants_in_seat),
        infants_on_lap=int(infants_on_lap),
    )
    if counts.adults < 1:
        raise ValidationError("At least 1 adult passenger is required.")
    if min(counts.children, counts.infants_in_seat, counts.infants_on_lap) < 0:
        raise ValidationError("Passenger counts cannot be negative.")
    if counts.infants_on_lap > counts.adults:
        raise ValidationError("Infants on lap cannot exceed the number of adults.")
    if counts.total > 9:
        raise ValidationError("Maximum total passengers per search is 9.")
    return counts


def parse_airline_codes(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse and validate comma-separated 2-character IATA airline codes."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        tokens = [part.strip().upper() for part in raw.split(",") if part.strip()]
    else:
        tokens = [str(part).strip().upper() for part in raw if str(part).strip()]
    deduped: list[str] = []
    for code in tokens:
        if not AIRLINE_CODE_PATTERN.match(code):
            raise ValidationError(
                f"Airline code {code!r} must be a 2-character IATA airline code (e.g., AI, 6E, EK)."
            )
        if code not in deduped:
            deduped.append(code)
    return tuple(deduped)


def parse_connection_codes(raw: str | Iterable[str] | None) -> tuple[str, ...]:
    """Parse and validate comma-separated 3-letter airport IATA codes for excluded connections."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        tokens = [part.strip().upper() for part in raw.split(",") if part.strip()]
    else:
        tokens = [str(part).strip().upper() for part in raw if str(part).strip()]
    deduped: list[str] = []
    for code in tokens:
        validated = validate_iata_code(code, "Excluded connection airport")
        if validated not in deduped:
            deduped.append(validated)
    return tuple(deduped)


def validate_hour_window(
    window: tuple[int, int] | None,
    label: str,
) -> tuple[int, int] | None:
    """Validate hour range (0..23) for outbound_times / return_times."""
    if window is None:
        return None
    start_hour, end_hour = int(window[0]), int(window[1])
    if not (0 <= start_hour <= 23 and 1 <= end_hour <= 24):
        raise ValidationError(f"{label} hours must be between 0 and 24.")
    if start_hour >= end_hour:
        raise ValidationError(f"{label} start hour ({start_hour}) must be earlier than end hour ({end_hour}).")
    return (start_hour, end_hour)


def validate_layover_duration(window: tuple[int, int] | None) -> tuple[int, int] | None:
    """Validate layover duration bounds in minutes."""
    if window is None:
        return None
    min_mins, max_mins = int(window[0]), int(window[1])
    if min_mins < 0 or max_mins <= 0:
        raise ValidationError("Layover duration bounds must be positive minutes.")
    if min_mins > max_mins:
        raise ValidationError(
            f"Minimum layover ({min_mins} min) cannot exceed maximum layover ({max_mins} min)."
        )
    return (min_mins, max_mins)


def validate_max_price(value: str | int | float | Decimal | None) -> Decimal | None:
    """Convert and validate optional maximum price as a positive Decimal."""
    if value is None or str(value).strip() == "":
        return None
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValidationError(f"Invalid maximum price: {value!r}.") from exc
    if amount <= 0:
        raise ValidationError("Maximum price must be greater than zero.")
    return amount.quantize(Decimal("0.01"))


def validate_filters(
    *,
    trip_type: TripType,
    stops: StopsFilter | int = StopsFilter.ANY,
    sort_by: SortOption | int = SortOption.TOP_FLIGHTS,
    max_price: str | int | float | Decimal | None = None,
    include_airlines: str | Iterable[str] | None = None,
    exclude_airlines: str | Iterable[str] | None = None,
    bags: int | None = None,
    outbound_times: tuple[int, int] | None = None,
    return_times: tuple[int, int] | None = None,
    layover_duration: tuple[int, int] | None = None,
    exclude_conns: str | Iterable[str] | None = None,
    max_duration: int | None = None,
    emissions_less_only: bool = False,
    deep_search: bool = False,
) -> SearchFilters:
    """Validate advanced search filters including mutual exclusivity checks."""
    included = parse_airline_codes(include_airlines)
    excluded = parse_airline_codes(exclude_airlines)
    if included and excluded:
        raise ValidationError(
            "include_airlines and exclude_airlines cannot be sent together. Choose one or the other."
        )

    validated_outbound_times = validate_hour_window(outbound_times, "Outbound departure window")
    validated_return_times = validate_hour_window(return_times, "Return departure window")
    if validated_return_times is not None and trip_type != TripType.ROUND_TRIP:
        raise ValidationError("return_times filter is only supported for round-trip searches.")

    validated_bags = None if bags is None else int(bags)
    if validated_bags is not None and (validated_bags < 0 or validated_bags > 9):
        raise ValidationError("Carry-on bags count must be between 0 and 9.")

    validated_max_duration = None if max_duration is None else int(max_duration)
    if validated_max_duration is not None and validated_max_duration <= 0:
        raise ValidationError("Maximum flight duration must be greater than 0 minutes.")

    return SearchFilters(
        stops=StopsFilter(int(stops)),
        sort_by=SortOption(int(sort_by)),
        max_price=validate_max_price(max_price),
        include_airlines=included,
        exclude_airlines=excluded,
        bags=validated_bags,
        outbound_times=validated_outbound_times,
        return_times=validated_return_times,
        layover_duration=validate_layover_duration(layover_duration),
        exclude_conns=parse_connection_codes(exclude_conns),
        max_duration=validated_max_duration,
        emissions_less_only=bool(emissions_less_only),
        deep_search=bool(deep_search),
    )


def validate_search_criteria(
    *,
    trip_type: TripType | int,
    origin: str = "",
    destination: str = "",
    outbound_date: date | None = None,
    return_date: date | None = None,
    multi_city_legs: Iterable[MultiCityLeg] | None = None,
    adults: int = 1,
    children: int = 0,
    infants_in_seat: int = 0,
    infants_on_lap: int = 0,
    cabin_class: CabinClass | int = CabinClass.ECONOMY,
    currency: str = "INR",
    hl: str = "en",
    gl: str = "in",
    filters: SearchFilters | None = None,
    departure_token: str | None = None,
    today: date | None = None,
) -> FlightSearchCriteria:
    """Validate complete flight search input prior to calling SerpAPI."""
    resolved_today = today or date.today()
    resolved_trip_type = TripType(int(trip_type))
    resolved_cabin = CabinClass(int(cabin_class))
    resolved_currency = validate_currency(currency)
    resolved_hl, resolved_gl = validate_locale(hl, gl)
    passengers = validate_passengers(adults, children, infants_in_seat, infants_on_lap)
    resolved_filters = filters or SearchFilters()
    if resolved_filters.return_times is not None and resolved_trip_type != TripType.ROUND_TRIP:
        raise ValidationError("return_times filter is only valid for round-trip searches.")

    cleaned_dep_token = departure_token.strip() if departure_token else None

    if resolved_trip_type == TripType.MULTI_CITY:
        raw_legs = list(multi_city_legs or [])
        if len(raw_legs) < 2 or len(raw_legs) > 5:
            raise ValidationError("Multi-city searches require between 2 and 5 legs.")
        validated_legs: list[MultiCityLeg] = []
        previous_date: date | None = None
        for idx, leg in enumerate(raw_legs, start=1):
            leg_dep = validate_iata_code(leg.departure_id, f"Leg {idx} origin")
            leg_arr = validate_iata_code(leg.arrival_id, f"Leg {idx} destination")
            if leg_dep == leg_arr:
                raise ValidationError(f"Leg {idx} origin and destination cannot be identical ({leg_dep}).")
            if leg.travel_date is None:
                raise ValidationError(f"Leg {idx} travel date is required.")
            if leg.travel_date < resolved_today:
                raise ValidationError(f"Leg {idx} travel date ({leg.travel_date}) cannot be in the past.")
            if previous_date and leg.travel_date < previous_date:
                raise ValidationError(
                    f"Leg {idx} date ({leg.travel_date}) cannot be earlier than the previous leg ({previous_date})."
                )
            previous_date = leg.travel_date
            validated_legs.append(
                MultiCityLeg(departure_id=leg_dep, arrival_id=leg_arr, travel_date=leg.travel_date)
            )
        return FlightSearchCriteria(
            trip_type=resolved_trip_type,
            origin=validated_legs[0].departure_id,
            destination=validated_legs[-1].arrival_id,
            outbound_date=validated_legs[0].travel_date,
            return_date=validated_legs[-1].travel_date,
            multi_city_legs=tuple(validated_legs),
            passengers=passengers,
            cabin_class=resolved_cabin,
            currency=resolved_currency,
            hl=resolved_hl,
            gl=resolved_gl,
            filters=resolved_filters,
            departure_token=cleaned_dep_token,
        )

    cleaned_origin = validate_iata_code(origin, "Origin airport")
    cleaned_destination = validate_iata_code(destination, "Destination airport")
    if cleaned_origin == cleaned_destination:
        raise ValidationError(f"Origin and destination airports must be different ({cleaned_origin}).")
    if outbound_date is None:
        raise ValidationError("Outbound travel date is required.")
    if outbound_date < resolved_today:
        raise ValidationError(f"Outbound date ({outbound_date}) cannot be in the past.")

    resolved_return_date: date | None = None
    if resolved_trip_type == TripType.ROUND_TRIP:
        if return_date is None:
            raise ValidationError("Return date is required for round-trip searches.")
        if return_date < resolved_today:
            raise ValidationError(f"Return date ({return_date}) cannot be in the past.")
        if return_date < outbound_date:
            raise ValidationError(
                f"Return date ({return_date}) cannot be earlier than outbound date ({outbound_date})."
            )
        resolved_return_date = return_date

    return FlightSearchCriteria(
        trip_type=resolved_trip_type,
        origin=cleaned_origin,
        destination=cleaned_destination,
        outbound_date=outbound_date,
        return_date=resolved_return_date,
        passengers=passengers,
        cabin_class=resolved_cabin,
        currency=resolved_currency,
        hl=resolved_hl,
        gl=resolved_gl,
        filters=resolved_filters,
        departure_token=cleaned_dep_token,
    )


def validate_opaque_token(token: str | None, token_name: str = "booking_token") -> str:
    """Ensure opaque SerpAPI tokens are non-empty strings and never fabricated."""
    cleaned = (token or "").strip()
    if not cleaned or len(cleaned) < 8:
        raise ValidationError(f"A valid API-returned {token_name} is required.")
    return cleaned
