"""Database repository handling transactional persistence, queries, and retention cleanup."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Iterator

from sqlalchemy import create_engine, delete, func, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, joinedload, sessionmaker

from logging_config import get_logger
from models import (
    AirportORM,
    ApiAuditORM,
    AppUserORM,
    Base,
    BookingOptionORM,
    FlightSegmentORM,
    ItineraryORM,
    LayoverORM,
    PriceWatchORM,
    SavedRouteORM,
    SearchORM,
)
from schemas import (
    AirportMetadata,
    BookingOption,
    CarbonEmissions,
    FlightSearchCriteria,
    FlightSearchResponse,
    FlightSegment,
    LayoverInfo,
    NormalizedItinerary,
    PriceInsights,
)

logger = get_logger("repository")


class RepositoryError(RuntimeError):
    """Raised when a database persistence or query operation fails."""


def build_engine(database_url: str, *, echo: bool = False) -> Engine:
    """Create a SQLAlchemy engine with safe connection pool settings."""
    connect_args: dict[str, Any] = {}
    if database_url.startswith("sqlite"):
        connect_args["check_same_thread"] = False
    return create_engine(
        database_url,
        echo=echo,
        pool_pre_ping=True,
        pool_recycle=1800,
        future=True,
        connect_args=connect_args,
    )


class FlightRepository:
    """Encapsulates all database reads, writes, transactions, and retention policies."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self._session_factory = sessionmaker(
            bind=engine,
            autoflush=False,
            expire_on_commit=False,
        )

    def create_schema(self) -> None:
        """Create tables if missing (primarily for local initialization and tests)."""
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Provide a transactional SQLAlchemy session with automatic rollback on failure."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception as exc:
            session.rollback()
            logger.error("Database transaction rolled back: %s", exc)
            raise RepositoryError("Database operation failed safely and was rolled back.") from exc
        finally:
            session.close()

    def health_check(self) -> tuple[bool, str]:
        """Verify database connectivity without exposing credentials."""
        try:
            with self.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            return True, "Database connection healthy."
        except Exception as exc:
            logger.warning("Database health check failed: %s", exc)
            return False, "Database connection unavailable."

    def _upsert_airport(self, session: Session, meta: AirportMetadata) -> AirportORM:
        code = meta.iata_code.strip().upper()
        airport = session.scalar(select(AirportORM).where(AirportORM.iata_code == code))
        if airport is None:
            airport = AirportORM(
                iata_code=code,
                airport_name=meta.airport_name,
                city=meta.city,
                country_code=meta.country_code,
            )
            session.add(airport)
            session.flush()
            return airport

        if meta.airport_name and not airport.airport_name:
            airport.airport_name = meta.airport_name
        if meta.city and not airport.city:
            airport.city = meta.city
        if meta.country_code and not airport.country_code:
            airport.country_code = meta.country_code
        return airport

    @staticmethod
    def _serialize_filters(criteria: FlightSearchCriteria) -> dict[str, Any]:
        filters_dict = asdict(criteria.filters)
        if filters_dict.get("max_price") is not None:
            filters_dict["max_price"] = str(filters_dict["max_price"])
        filters_dict["stops"] = int(criteria.filters.stops)
        filters_dict["sort_by"] = int(criteria.filters.sort_by)
        return filters_dict

    @staticmethod
    def _serialize_price_insights(insights: PriceInsights | None) -> dict[str, Any] | None:
        if insights is None:
            return None
        return {
            "lowest_price": str(insights.lowest_price) if insights.lowest_price is not None else None,
            "currency": insights.currency,
            "price_level": insights.price_level,
            "typical_price_range": (
                [str(insights.typical_price_range[0]), str(insights.typical_price_range[1])]
                if insights.typical_price_range
                else None
            ),
            "price_history": [[ts, str(val)] for ts, val in insights.price_history],
        }

    def persist_search_response(
        self,
        response: FlightSearchResponse,
        *,
        user_id: int | None = None,
    ) -> int:
        """
        Persist search metadata, airports, itineraries, segments, and layovers atomically.

        Persistence rule:
        - SUCCESS searches save search + all itineraries/segments/layovers in one transaction.
        - EMPTY searches save only the search summary (status='EMPTY', result_count=0).
        - Idempotent on correlation_id: returns existing search_id if already persisted.
        """
        with self.session_scope() as session:
            existing_id = session.scalar(
                select(SearchORM.search_id).where(SearchORM.correlation_id == response.correlation_id)
            )
            if existing_id is not None:
                return int(existing_id)

            airport_map: dict[str, AirportMetadata] = {
                a.iata_code.upper(): a for a in response.airports
            }
            criteria = response.criteria
            src_code = criteria.origin or (
                criteria.multi_city_legs[0].departure_id if criteria.multi_city_legs else ""
            )
            dst_code = criteria.destination or (
                criteria.multi_city_legs[-1].arrival_id if criteria.multi_city_legs else ""
            )

            src_airport = self._upsert_airport(
                session, airport_map.get(src_code, AirportMetadata(iata_code=src_code))
            )
            dst_airport = self._upsert_airport(
                session, airport_map.get(dst_code, AirportMetadata(iata_code=dst_code))
            )
            for meta in response.airports:
                if meta.iata_code.upper() not in {src_code, dst_code}:
                    self._upsert_airport(session, meta)

            multi_city_payload = (
                [
                    {
                        "departure_id": leg.departure_id,
                        "arrival_id": leg.arrival_id,
                        "date": leg.travel_date.isoformat(),
                    }
                    for leg in criteria.multi_city_legs
                ]
                if criteria.multi_city_legs
                else None
            )

            all_itins = response.all_itineraries
            search_row = SearchORM(
                correlation_id=response.correlation_id,
                user_id=user_id,
                source_airport_id=src_airport.airport_id,
                destination_airport_id=dst_airport.airport_id,
                outbound_date=criteria.outbound_date or date.today(),
                return_date=criteria.return_date,
                multi_city_json=multi_city_payload,
                trip_type=int(criteria.trip_type),
                adults=criteria.passengers.adults,
                children=criteria.passengers.children,
                infants_in_seat=criteria.passengers.infants_in_seat,
                infants_on_lap=criteria.passengers.infants_on_lap,
                cabin_class=int(criteria.cabin_class),
                currency=criteria.currency,
                hl=criteria.hl,
                gl=criteria.gl,
                filter_json=self._serialize_filters(criteria),
                price_insights_json=self._serialize_price_insights(response.price_insights),
                status=response.status,
                result_count=len(all_itins),
                searched_at=response.retrieved_at_utc.replace(tzinfo=None),
            )
            session.add(search_row)
            session.flush()

            for itin in all_itins:
                itin_row = ItineraryORM(
                    search_id=search_row.search_id,
                    itinerary_key=itin.itinerary_key,
                    result_group=itin.result_group,
                    total_price=itin.total_price,
                    currency=itin.currency,
                    total_duration_minutes=itin.total_duration_minutes,
                    stops_count=itin.stops_count,
                    airlines_summary=", ".join(itin.airlines)[:255] if itin.airlines else None,
                    carbon_this_flight_grams=(
                        itin.carbon_emissions.this_flight_grams if itin.carbon_emissions else None
                    ),
                    carbon_typical_grams=(
                        itin.carbon_emissions.typical_for_route_grams
                        if itin.carbon_emissions
                        else None
                    ),
                    carbon_diff_percent=(
                        itin.carbon_emissions.difference_percent if itin.carbon_emissions else None
                    ),
                    departure_token=itin.departure_token,
                    booking_token=itin.booking_token,
                )
                session.add(itin_row)
                session.flush()

                for seg in itin.segments:
                    session.add(
                        FlightSegmentORM(
                            itinerary_id=itin_row.itinerary_id,
                            segment_order=seg.segment_order,
                            airline=seg.airline[:100],
                            flight_number=seg.flight_number[:30] if seg.flight_number else None,
                            departure_airport=seg.departure_airport_code[:10],
                            departure_airport_name=(
                                seg.departure_airport_name[:150]
                                if seg.departure_airport_name
                                else None
                            ),
                            departure_time_text=seg.departure_time_text,
                            departure_datetime=seg.departure_datetime,
                            departure_terminal=seg.departure_terminal,
                            arrival_airport=seg.arrival_airport_code[:10],
                            arrival_airport_name=(
                                seg.arrival_airport_name[:150] if seg.arrival_airport_name else None
                            ),
                            arrival_time_text=seg.arrival_time_text,
                            arrival_datetime=seg.arrival_datetime,
                            arrival_terminal=seg.arrival_terminal,
                            duration_minutes=seg.duration_minutes,
                            airplane=seg.airplane[:100] if seg.airplane else None,
                            legroom=seg.legroom[:40] if seg.legroom else None,
                            travel_class=seg.travel_class[:40] if seg.travel_class else None,
                            often_delayed=seg.often_delayed_by_over_30_min,
                            overnight=seg.overnight,
                        )
                    )

                for lay in itin.layovers:
                    session.add(
                        LayoverORM(
                            itinerary_id=itin_row.itinerary_id,
                            after_segment_order=lay.after_segment_order,
                            airport_code=lay.airport_code[:10],
                            airport_name=lay.airport_name[:150] if lay.airport_name else None,
                            duration_minutes=lay.duration_minutes,
                            overnight=lay.overnight,
                        )
                    )

            return int(search_row.search_id)

    def record_api_audit(
        self,
        *,
        correlation_id: str,
        endpoint_action: str,
        outcome: str,
        status_category: str,
        latency_ms: int,
        http_status: int | None = None,
        cache_hit: bool = False,
        search_id: int | None = None,
        error_summary: str | None = None,
    ) -> None:
        """Write an operational telemetry event without ever storing secrets."""
        with self.session_scope() as session:
            session.add(
                ApiAuditORM(
                    correlation_id=correlation_id,
                    search_id=search_id,
                    endpoint_action=endpoint_action[:40],
                    outcome=outcome[:20],
                    status_category=status_category[:40],
                    http_status=http_status,
                    latency_ms=max(0, int(latency_ms)),
                    cache_hit=bool(cache_hit),
                    error_summary=error_summary[:500] if error_summary else None,
                )
            )

    def save_booking_options(
        self,
        *,
        search_id: int,
        itinerary_key: str,
        options: tuple[BookingOption, ...],
        retrieved_at_utc: datetime,
    ) -> int:
        """Persist retrieved booking options for an existing itinerary cleanly."""
        with self.session_scope() as session:
            itin_row = session.scalar(
                select(ItineraryORM).where(
                    ItineraryORM.search_id == search_id,
                    ItineraryORM.itinerary_key == itinerary_key,
                )
            )
            if itin_row is None:
                return 0

            # Replace stale options for this itinerary so repeat lookups remain idempotent
            session.execute(
                delete(BookingOptionORM).where(
                    BookingOptionORM.itinerary_id == itin_row.itinerary_id
                )
            )
            for opt in options:
                session.add(
                    BookingOptionORM(
                        itinerary_id=itin_row.itinerary_id,
                        provider_name=opt.provider_name[:120],
                        price=opt.price,
                        currency=opt.currency,
                        booking_url=opt.booking_url,
                        option_title=opt.option_title[:120] if opt.option_title else None,
                        fare_details_json={
                            "baggage_prices": list(opt.baggage_prices),
                            "extensions": list(opt.extensions),
                            "is_split_ticket": opt.is_split_ticket,
                            **opt.fare_details,
                        },
                        retrieved_at=retrieved_at_utc.replace(tzinfo=None),
                    )
                )
            return len(options)

    def list_recent_searches(self, limit: int = 25, user_id: int | None = None) -> list[dict[str, Any]]:
        """Retrieve recent search headers for the Search History tab."""
        with self.session_scope() as session:
            stmt = (
                select(SearchORM)
                .options(
                    joinedload(SearchORM.source_airport),
                    joinedload(SearchORM.destination_airport),
                )
                .order_by(SearchORM.searched_at.desc())
                .limit(limit)
            )
            if user_id is not None:
                stmt = stmt.where(SearchORM.user_id == user_id)
            rows = session.scalars(stmt).all()
            return [
                {
                    "search_id": row.search_id,
                    "correlation_id": row.correlation_id,
                    "origin": row.source_airport.iata_code,
                    "destination": row.destination_airport.iata_code,
                    "outbound_date": row.outbound_date,
                    "return_date": row.return_date,
                    "trip_type": row.trip_type,
                    "cabin_class": row.cabin_class,
                    "currency": row.currency,
                    "status": row.status,
                    "result_count": row.result_count,
                    "searched_at": row.searched_at,
                }
                for row in rows
            ]

    def load_search_itineraries(self, search_id: int) -> tuple[dict[str, Any] | None, list[NormalizedItinerary]]:
        """Hydrate a historical search and all its normalized itineraries, segments, and layovers."""
        with self.session_scope() as session:
            row = session.scalar(
                select(SearchORM)
                .where(SearchORM.search_id == search_id)
                .options(
                    joinedload(SearchORM.source_airport),
                    joinedload(SearchORM.destination_airport),
                    joinedload(SearchORM.itineraries).joinedload(ItineraryORM.segments),
                    joinedload(SearchORM.itineraries).joinedload(ItineraryORM.layovers),
                )
            )
            if row is None:
                return None, []

            header = {
                "search_id": row.search_id,
                "correlation_id": row.correlation_id,
                "origin": row.source_airport.iata_code,
                "destination": row.destination_airport.iata_code,
                "outbound_date": row.outbound_date,
                "return_date": row.return_date,
                "trip_type": row.trip_type,
                "cabin_class": row.cabin_class,
                "currency": row.currency,
                "status": row.status,
                "result_count": row.result_count,
                "searched_at": row.searched_at,
                "price_insights": row.price_insights_json,
            }

            itineraries: list[NormalizedItinerary] = []
            for itin in row.itineraries:
                segments = tuple(
                    FlightSegment(
                        segment_order=seg.segment_order,
                        airline=seg.airline,
                        flight_number=seg.flight_number,
                        departure_airport_code=seg.departure_airport,
                        departure_airport_name=seg.departure_airport_name,
                        departure_time_text=seg.departure_time_text,
                        departure_datetime=seg.departure_datetime,
                        departure_terminal=seg.departure_terminal,
                        arrival_airport_code=seg.arrival_airport,
                        arrival_airport_name=seg.arrival_airport_name,
                        arrival_time_text=seg.arrival_time_text,
                        arrival_datetime=seg.arrival_datetime,
                        arrival_terminal=seg.arrival_terminal,
                        duration_minutes=seg.duration_minutes,
                        airplane=seg.airplane,
                        legroom=seg.legroom,
                        travel_class=seg.travel_class,
                        often_delayed_by_over_30_min=seg.often_delayed,
                        overnight=seg.overnight,
                    )
                    for seg in itin.segments
                )
                layovers = tuple(
                    LayoverInfo(
                        after_segment_order=lay.after_segment_order,
                        airport_code=lay.airport_code,
                        airport_name=lay.airport_name,
                        duration_minutes=lay.duration_minutes,
                        overnight=lay.overnight,
                    )
                    for lay in itin.layovers
                )
                emissions = None
                if itin.carbon_this_flight_grams is not None:
                    emissions = CarbonEmissions(
                        this_flight_grams=itin.carbon_this_flight_grams,
                        typical_for_route_grams=itin.carbon_typical_grams,
                        difference_percent=itin.carbon_diff_percent,
                    )
                airlines = tuple(
                    part.strip()
                    for part in (itin.airlines_summary or "").split(",")
                    if part.strip()
                )
                itineraries.append(
                    NormalizedItinerary(
                        itinerary_key=itin.itinerary_key,
                        result_group=itin.result_group,
                        total_price=Decimal(str(itin.total_price))
                        if itin.total_price is not None
                        else None,
                        currency=itin.currency,
                        total_duration_minutes=itin.total_duration_minutes,
                        stops_count=itin.stops_count,
                        airlines=airlines,
                        segments=segments,
                        layovers=layovers,
                        carbon_emissions=emissions,
                        departure_token=itin.departure_token,
                        booking_token=itin.booking_token,
                    )
                )
            return header, itineraries

    def get_fare_observations(
        self,
        *,
        origin: str | None = None,
        destination: str | None = None,
        currency: str | None = None,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        """Query stored historical fare observations for the Fare Trend dashboard."""
        with self.session_scope() as session:
            src_alias = AirportORM.__table__.alias("src_airports")
            dst_alias = AirportORM.__table__.alias("dst_airports")
            stmt = (
                select(
                    SearchORM.searched_at,
                    SearchORM.outbound_date,
                    src_alias.c.iata_code.label("origin"),
                    dst_alias.c.iata_code.label("destination"),
                    ItineraryORM.total_price,
                    ItineraryORM.currency,
                    ItineraryORM.stops_count,
                    ItineraryORM.airlines_summary,
                    ItineraryORM.carbon_this_flight_grams,
                    ItineraryORM.carbon_diff_percent,
                )
                .join(ItineraryORM, ItineraryORM.search_id == SearchORM.search_id)
                .join(src_alias, SearchORM.source_airport_id == src_alias.c.airport_id)
                .join(dst_alias, SearchORM.destination_airport_id == dst_alias.c.airport_id)
                .where(ItineraryORM.total_price.is_not(None))
                .order_by(SearchORM.searched_at.desc())
                .limit(limit)
            )
            if origin:
                stmt = stmt.where(src_alias.c.iata_code == origin.upper())
            if destination:
                stmt = stmt.where(dst_alias.c.iata_code == destination.upper())
            if currency:
                stmt = stmt.where(ItineraryORM.currency == currency.upper())

            rows = session.execute(stmt).mappings().all()
            return [dict(r) for r in rows]

    def get_operational_metrics(self) -> dict[str, Any]:
        """Compute API call volume, latency, error rate, and cache hit rate from api_audit."""
        with self.session_scope() as session:
            total_calls = session.scalar(select(func.count(ApiAuditORM.audit_id))) or 0
            cache_hits = (
                session.scalar(
                    select(func.count(ApiAuditORM.audit_id)).where(ApiAuditORM.cache_hit.is_(True))
                )
                or 0
            )
            error_count = (
                session.scalar(
                    select(func.count(ApiAuditORM.audit_id)).where(ApiAuditORM.outcome == "ERROR")
                )
                or 0
            )
            avg_latency = session.scalar(select(func.avg(ApiAuditORM.latency_ms))) or 0.0
            recent_events = session.scalars(
                select(ApiAuditORM).order_by(ApiAuditORM.created_at.desc()).limit(30)
            ).all()

            return {
                "total_calls": int(total_calls),
                "cache_hits": int(cache_hits),
                "cache_hit_rate_pct": round((cache_hits / total_calls) * 100, 1)
                if total_calls
                else 0.0,
                "error_count": int(error_count),
                "error_rate_pct": round((error_count / total_calls) * 100, 1)
                if total_calls
                else 0.0,
                "avg_latency_ms": round(float(avg_latency), 1),
                "recent_events": [
                    {
                        "created_at": ev.created_at,
                        "correlation_id": ev.correlation_id,
                        "endpoint_action": ev.endpoint_action,
                        "outcome": ev.outcome,
                        "status_category": ev.status_category,
                        "http_status": ev.http_status,
                        "latency_ms": ev.latency_ms,
                        "cache_hit": ev.cache_hit,
                        "error_summary": ev.error_summary,
                    }
                    for ev in recent_events
                ],
            }

    # --- Saved routes & price watches ---

    def save_route(
        self,
        *,
        origin: str,
        destination: str,
        trip_type: int,
        cabin_class: int,
        currency: str,
        label: str | None = None,
        user_id: int | None = None,
    ) -> int:
        with self.session_scope() as session:
            row = SavedRouteORM(
                user_id=user_id,
                origin_iata=origin.upper(),
                destination_iata=destination.upper(),
                trip_type=trip_type,
                cabin_class=cabin_class,
                currency=currency.upper(),
                label=label[:120] if label else None,
            )
            session.add(row)
            session.flush()
            return int(row.saved_route_id)

    def list_saved_routes(self, user_id: int | None = None) -> list[dict[str, Any]]:
        with self.session_scope() as session:
            stmt = select(SavedRouteORM).order_by(SavedRouteORM.created_at.desc())
            if user_id is not None:
                stmt = stmt.where(SavedRouteORM.user_id == user_id)
            rows = session.scalars(stmt).all()
            return [
                {
                    "saved_route_id": r.saved_route_id,
                    "origin_iata": r.origin_iata,
                    "destination_iata": r.destination_iata,
                    "trip_type": r.trip_type,
                    "cabin_class": r.cabin_class,
                    "currency": r.currency,
                    "label": r.label,
                    "created_at": r.created_at,
                }
                for r in rows
            ]

    def delete_saved_route(self, saved_route_id: int) -> None:
        with self.session_scope() as session:
            session.execute(
                delete(SavedRouteORM).where(SavedRouteORM.saved_route_id == saved_route_id)
            )

    def create_price_watch(
        self,
        *,
        origin: str,
        destination: str,
        outbound_date: date,
        return_date: date | None,
        trip_type: int,
        cabin_class: int,
        currency: str,
        target_price: Decimal,
        notify_email: str | None = None,
        user_id: int | None = None,
    ) -> int:
        with self.session_scope() as session:
            row = PriceWatchORM(
                user_id=user_id,
                origin_iata=origin.upper(),
                destination_iata=destination.upper(),
                outbound_date=outbound_date,
                return_date=return_date,
                trip_type=trip_type,
                cabin_class=cabin_class,
                currency=currency.upper(),
                target_price=target_price,
                notify_email=notify_email[:160] if notify_email else None,
            )
            session.add(row)
            session.flush()
            return int(row.watch_id)

    def list_price_watches(self, user_id: int | None = None) -> list[dict[str, Any]]:
        with self.session_scope() as session:
            stmt = select(PriceWatchORM).order_by(PriceWatchORM.created_at.desc())
            if user_id is not None:
                stmt = stmt.where(PriceWatchORM.user_id == user_id)
            rows = session.scalars(stmt).all()
            return [
                {
                    "watch_id": w.watch_id,
                    "origin_iata": w.origin_iata,
                    "destination_iata": w.destination_iata,
                    "outbound_date": w.outbound_date,
                    "return_date": w.return_date,
                    "trip_type": w.trip_type,
                    "cabin_class": w.cabin_class,
                    "currency": w.currency,
                    "target_price": w.target_price,
                    "last_observed_price": w.last_observed_price,
                    "last_checked_at": w.last_checked_at,
                    "is_active": w.is_active,
                    "notify_email": w.notify_email,
                }
                for w in rows
            ]

    def update_price_watch_check(
        self, watch_id: int, observed_price: Decimal | None, checked_at: datetime
    ) -> None:
        with self.session_scope() as session:
            row = session.scalar(select(PriceWatchORM).where(PriceWatchORM.watch_id == watch_id))
            if row is not None:
                row.last_observed_price = observed_price
                row.last_checked_at = checked_at.replace(tzinfo=None)

    def toggle_price_watch(self, watch_id: int, is_active: bool) -> None:
        with self.session_scope() as session:
            row = session.scalar(select(PriceWatchORM).where(PriceWatchORM.watch_id == watch_id))
            if row is not None:
                row.is_active = bool(is_active)

    def delete_price_watch(self, watch_id: int) -> None:
        with self.session_scope() as session:
            session.execute(delete(PriceWatchORM).where(PriceWatchORM.watch_id == watch_id))

    # --- Users ---

    def create_user(
        self, *, username: str, email: str, password_hash: str, role: str = "USER"
    ) -> int:
        with self.session_scope() as session:
            user = AppUserORM(
                username=username.strip(),
                email=email.strip().lower(),
                password_hash=password_hash,
                role=role,
            )
            session.add(user)
            session.flush()
            return int(user.user_id)

    def get_user_by_username(self, username: str) -> dict[str, Any] | None:
        with self.session_scope() as session:
            user = session.scalar(
                select(AppUserORM).where(AppUserORM.username == username.strip())
            )
            if user is None:
                return None
            return {
                "user_id": user.user_id,
                "username": user.username,
                "email": user.email,
                "password_hash": user.password_hash,
                "role": user.role,
                "is_active": user.is_active,
            }

    # --- Retention ---

    def purge_expired_records(
        self,
        *,
        search_retention_days: int,
        audit_retention_days: int,
        now_utc: datetime | None = None,
    ) -> dict[str, int]:
        """Delete expired searches (cascading child records) and old audit rows."""
        reference = (now_utc or datetime.now(timezone.utc)).replace(tzinfo=None)
        search_cutoff = reference - timedelta(days=search_retention_days)
        audit_cutoff = reference - timedelta(days=audit_retention_days)
        with self.session_scope() as session:
            deleted_audits = (
                session.execute(
                    delete(ApiAuditORM).where(ApiAuditORM.created_at < audit_cutoff)
                ).rowcount
                or 0
            )
            deleted_searches = (
                session.execute(
                    delete(SearchORM).where(SearchORM.searched_at < search_cutoff)
                ).rowcount
                or 0
            )
        return {
            "deleted_searches": int(deleted_searches),
            "deleted_audits": int(deleted_audits),
        }
