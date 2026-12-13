"""SQLAlchemy 2.x ORM models for the Flight Search Intelligence Platform."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utc_now() -> datetime:
    """Return timezone-naive UTC datetime for consistent MySQL/SQLite persistence."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Declarative base for all ORM entities."""


class AirportORM(Base):
    __tablename__ = "airports"

    airport_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    iata_code: Mapped[str] = mapped_column(String(10), unique=True, nullable=False)
    airport_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    city: Mapped[str | None] = mapped_column(String(100), nullable=True)
    country_code: Mapped[str | None] = mapped_column(String(2), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class AppUserORM(Base):
    __tablename__ = "app_users"

    user_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(160), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="USER", nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class SearchORM(Base):
    __tablename__ = "searches"
    __table_args__ = (
        Index("idx_searches_route_date", "source_airport_id", "destination_airport_id", "outbound_date"),
        Index("idx_searches_searched_at", "searched_at"),
        Index("idx_searches_correlation", "correlation_id"),
    )

    search_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_users.user_id", ondelete="SET NULL"), nullable=True
    )
    source_airport_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("airports.airport_id", ondelete="RESTRICT"), nullable=False
    )
    destination_airport_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("airports.airport_id", ondelete="RESTRICT"), nullable=False
    )
    outbound_date: Mapped[date] = mapped_column(Date, nullable=False)
    return_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    multi_city_json: Mapped[list[dict[str, Any]] | None] = mapped_column(JSON, nullable=True)
    trip_type: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    adults: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    children: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    infants_in_seat: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    infants_on_lap: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    cabin_class: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    hl: Mapped[str] = mapped_column(String(10), default="en", nullable=False)
    gl: Mapped[str] = mapped_column(String(2), default="in", nullable=False)
    filter_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    price_insights_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    result_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    searched_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    source_airport: Mapped[AirportORM] = relationship(foreign_keys=[source_airport_id])
    destination_airport: Mapped[AirportORM] = relationship(foreign_keys=[destination_airport_id])
    itineraries: Mapped[list[ItineraryORM]] = relationship(
        back_populates="search",
        cascade="all, delete-orphan",
        order_by="ItineraryORM.itinerary_id",
    )


class ItineraryORM(Base):
    __tablename__ = "itineraries"
    __table_args__ = (
        UniqueConstraint("search_id", "itinerary_key", name="uq_itineraries_search_key"),
        Index("idx_itineraries_search_price", "search_id", "total_price"),
    )

    itinerary_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    search_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("searches.search_id", ondelete="CASCADE"), nullable=False
    )
    itinerary_key: Mapped[str] = mapped_column(String(64), nullable=False)
    result_group: Mapped[str] = mapped_column(String(20), nullable=False)
    total_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    total_duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    stops_count: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    airlines_summary: Mapped[str | None] = mapped_column(String(255), nullable=True)
    carbon_this_flight_grams: Mapped[int | None] = mapped_column(Integer, nullable=True)
    carbon_typical_grams: Mapped[int | None] = mapped_column(Integer, nullable=True)
    carbon_diff_percent: Mapped[int | None] = mapped_column(Integer, nullable=True)
    departure_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    booking_token: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_favourite: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    search: Mapped[SearchORM] = relationship(back_populates="itineraries")
    segments: Mapped[list[FlightSegmentORM]] = relationship(
        back_populates="itinerary",
        cascade="all, delete-orphan",
        order_by="FlightSegmentORM.segment_order",
    )
    layovers: Mapped[list[LayoverORM]] = relationship(
        back_populates="itinerary",
        cascade="all, delete-orphan",
        order_by="LayoverORM.after_segment_order",
    )
    booking_options: Mapped[list[BookingOptionORM]] = relationship(
        back_populates="itinerary",
        cascade="all, delete-orphan",
        order_by="BookingOptionORM.booking_option_id",
    )


class FlightSegmentORM(Base):
    __tablename__ = "flight_segments"
    __table_args__ = (
        UniqueConstraint("itinerary_id", "segment_order", name="uq_segments_itinerary_order"),
        Index("idx_segments_airline", "airline"),
    )

    segment_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    itinerary_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itineraries.itinerary_id", ondelete="CASCADE"), nullable=False
    )
    segment_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    airline: Mapped[str] = mapped_column(String(100), nullable=False)
    flight_number: Mapped[str | None] = mapped_column(String(30), nullable=True)
    departure_airport: Mapped[str] = mapped_column(String(10), nullable=False)
    departure_airport_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    departure_time_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    departure_datetime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    departure_terminal: Mapped[str | None] = mapped_column(String(20), nullable=True)
    arrival_airport: Mapped[str] = mapped_column(String(10), nullable=False)
    arrival_airport_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    arrival_time_text: Mapped[str | None] = mapped_column(String(32), nullable=True)
    arrival_datetime: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    arrival_terminal: Mapped[str | None] = mapped_column(String(20), nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    airplane: Mapped[str | None] = mapped_column(String(100), nullable=True)
    legroom: Mapped[str | None] = mapped_column(String(40), nullable=True)
    travel_class: Mapped[str | None] = mapped_column(String(40), nullable=True)
    often_delayed: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    overnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    itinerary: Mapped[ItineraryORM] = relationship(back_populates="segments")


class LayoverORM(Base):
    __tablename__ = "layovers"
    __table_args__ = (Index("idx_layovers_itinerary", "itinerary_id"),)

    layover_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    itinerary_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itineraries.itinerary_id", ondelete="CASCADE"), nullable=False
    )
    after_segment_order: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    airport_code: Mapped[str] = mapped_column(String(10), nullable=False)
    airport_name: Mapped[str | None] = mapped_column(String(150), nullable=True)
    duration_minutes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    overnight: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    itinerary: Mapped[ItineraryORM] = relationship(back_populates="layovers")


class BookingOptionORM(Base):
    __tablename__ = "booking_options"
    __table_args__ = (Index("idx_booking_options_itinerary", "itinerary_id"),)

    booking_option_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    itinerary_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("itineraries.itinerary_id", ondelete="CASCADE"), nullable=False
    )
    provider_name: Mapped[str] = mapped_column(String(120), nullable=False)
    price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    currency: Mapped[str] = mapped_column(String(3), nullable=False)
    booking_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    option_title: Mapped[str | None] = mapped_column(String(120), nullable=True)
    fare_details_json: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)

    itinerary: Mapped[ItineraryORM] = relationship(back_populates="booking_options")


class ApiAuditORM(Base):
    __tablename__ = "api_audit"
    __table_args__ = (
        Index("idx_api_audit_created_at", "created_at"),
        Index("idx_api_audit_outcome", "outcome", "status_category"),
    )

    audit_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    correlation_id: Mapped[str] = mapped_column(String(64), nullable=False)
    search_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("searches.search_id", ondelete="SET NULL"), nullable=True
    )
    endpoint_action: Mapped[str] = mapped_column(String(40), nullable=False)
    outcome: Mapped[str] = mapped_column(String(20), nullable=False)
    status_category: Mapped[str] = mapped_column(String(40), nullable=False)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    error_summary: Mapped[str | None] = mapped_column(String(500), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class SavedRouteORM(Base):
    __tablename__ = "saved_routes"
    __table_args__ = (Index("idx_saved_routes_user", "user_id"),)

    saved_route_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_users.user_id", ondelete="CASCADE"), nullable=True
    )
    origin_iata: Mapped[str] = mapped_column(String(10), nullable=False)
    destination_iata: Mapped[str] = mapped_column(String(10), nullable=False)
    trip_type: Mapped[int] = mapped_column(SmallInteger, default=2, nullable=False)
    cabin_class: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    label: Mapped[str | None] = mapped_column(String(120), nullable=True)
    is_favourite: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)


class PriceWatchORM(Base):
    __tablename__ = "price_watches"
    __table_args__ = (Index("idx_price_watches_active", "is_active", "outbound_date"),)

    watch_id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("app_users.user_id", ondelete="CASCADE"), nullable=True
    )
    origin_iata: Mapped[str] = mapped_column(String(10), nullable=False)
    destination_iata: Mapped[str] = mapped_column(String(10), nullable=False)
    outbound_date: Mapped[date] = mapped_column(Date, nullable=False)
    return_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    trip_type: Mapped[int] = mapped_column(SmallInteger, default=2, nullable=False)
    cabin_class: Mapped[int] = mapped_column(SmallInteger, default=1, nullable=False)
    currency: Mapped[str] = mapped_column(String(3), default="INR", nullable=False)
    target_price: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    last_observed_price: Mapped[Decimal | None] = mapped_column(Numeric(12, 2), nullable=True)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    notify_email: Mapped[str | None] = mapped_column(String(160), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=utc_now, nullable=False)
