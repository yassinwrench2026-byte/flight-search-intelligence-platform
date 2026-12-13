"""Unit tests for domain input validators."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

import pytest

from schemas import CabinClass, MultiCityLeg, SortOption, StopsFilter, TripType
from validators import (
    ValidationError,
    validate_filters,
    validate_iata_code,
    validate_opaque_token,
    validate_passengers,
    validate_search_criteria,
)


def test_validate_iata_code_normalizes_uppercase() -> None:
    assert validate_iata_code(" maa ") == "MAA"


@pytest.mark.parametrize("bad_code", ["", "MA", "MAAA", "12A", "M1A"])
def test_validate_iata_code_rejects_invalid(bad_code: str) -> None:
    with pytest.raises(ValidationError):
        validate_iata_code(bad_code)


def test_validate_search_criteria_one_way_inr_default() -> None:
    today = date(2027, 1, 1)
    criteria = validate_search_criteria(
        trip_type=TripType.ONE_WAY,
        origin="maa",
        destination="del",
        outbound_date=today + timedelta(days=5),
        today=today,
    )
    assert criteria.origin == "MAA"
    assert criteria.destination == "DEL"
    assert criteria.currency == "INR"
    assert criteria.gl == "in"
    assert criteria.cabin_class == CabinClass.ECONOMY


def test_validate_search_criteria_rejects_same_origin_dest() -> None:
    today = date(2027, 1, 1)
    with pytest.raises(ValidationError, match="different"):
        validate_search_criteria(
            trip_type=TripType.ONE_WAY,
            origin="DEL",
            destination="DEL",
            outbound_date=today + timedelta(days=1),
            today=today,
        )


def test_validate_search_criteria_rejects_past_date() -> None:
    today = date(2027, 1, 10)
    with pytest.raises(ValidationError, match="past"):
        validate_search_criteria(
            trip_type=TripType.ONE_WAY,
            origin="MAA",
            destination="DEL",
            outbound_date=today - timedelta(days=1),
            today=today,
        )


def test_validate_round_trip_date_rules() -> None:
    today = date(2027, 1, 1)
    with pytest.raises(ValidationError, match="Return date is required"):
        validate_search_criteria(
            trip_type=TripType.ROUND_TRIP,
            origin="MAA",
            destination="DEL",
            outbound_date=today + timedelta(days=5),
            return_date=None,
            today=today,
        )

    with pytest.raises(ValidationError, match="earlier than outbound"):
        validate_search_criteria(
            trip_type=TripType.ROUND_TRIP,
            origin="MAA",
            destination="DEL",
            outbound_date=today + timedelta(days=10),
            return_date=today + timedelta(days=5),
            today=today,
        )


def test_validate_multi_city_legs() -> None:
    today = date(2027, 1, 1)
    legs = [
        MultiCityLeg("MAA", "DEL", today + timedelta(days=5)),
        MultiCityLeg("DEL", "BOM", today + timedelta(days=8)),
    ]
    criteria = validate_search_criteria(
        trip_type=TripType.MULTI_CITY,
        multi_city_legs=legs,
        today=today,
    )
    assert len(criteria.multi_city_legs) == 2

    with pytest.raises(ValidationError, match="between 2 and 5"):
        validate_search_criteria(
            trip_type=TripType.MULTI_CITY,
            multi_city_legs=[legs[0]],
            today=today,
        )

    with pytest.raises(ValidationError, match="earlier than the previous leg"):
        validate_search_criteria(
            trip_type=TripType.MULTI_CITY,
            multi_city_legs=[
                MultiCityLeg("MAA", "DEL", today + timedelta(days=10)),
                MultiCityLeg("DEL", "BOM", today + timedelta(days=5)),
            ],
            today=today,
        )


def test_validate_passengers_constraints() -> None:
    counts = validate_passengers(adults=2, children=1, infants_in_seat=1, infants_on_lap=1)
    assert counts.total == 5

    with pytest.raises(ValidationError, match="At least 1 adult"):
        validate_passengers(adults=0)
    with pytest.raises(ValidationError, match="Infants on lap"):
        validate_passengers(adults=1, infants_on_lap=2)
    with pytest.raises(ValidationError, match="Maximum total passengers"):
        validate_passengers(adults=5, children=5)


def test_validate_filters_mutual_exclusivity_and_bounds() -> None:
    with pytest.raises(ValidationError, match="cannot be sent together"):
        validate_filters(
            trip_type=TripType.ONE_WAY,
            include_airlines="AI,6E",
            exclude_airlines="SG",
        )

    with pytest.raises(ValidationError, match="round-trip"):
        validate_filters(
            trip_type=TripType.ONE_WAY,
            return_times=(8, 18),
        )

    with pytest.raises(ValidationError, match="Minimum layover"):
        validate_filters(
            trip_type=TripType.ONE_WAY,
            layover_duration=(240, 60),
        )

    valid = validate_filters(
        trip_type=TripType.ROUND_TRIP,
        stops=StopsFilter.ONE_STOP_OR_FEWER,
        sort_by=SortOption.PRICE,
        max_price="12500.50",
        include_airlines="ai, 6e",
        bags=1,
        outbound_times=(6, 12),
        return_times=(16, 23),
        layover_duration=(45, 180),
        exclude_conns="bom,hyd",
        max_duration=600,
        emissions_less_only=True,
        deep_search=True,
    )
    assert valid.max_price == Decimal("12500.50")
    assert valid.include_airlines == ("AI", "6E")
    assert valid.exclude_conns == ("BOM", "HYD")


def test_validate_opaque_token() -> None:
    assert validate_opaque_token("tok_valid_12345") == "tok_valid_12345"
    with pytest.raises(ValidationError):
        validate_opaque_token("short")
