"""Streamlit entrypoint for the Flight Search Intelligence Platform."""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from typing import Any

import altair as alt
import pandas as pd
import streamlit as st

from analytics_service import summarize_observed_fares
from auth_service import AuthError, AuthService
from cache import TTLCache
from config import AppConfig, ConfigurationError, load_config
from flight_service import (
    FlightSearchService,
    RateLimitExceededError,
    build_comparison_rows,
    filter_and_sort_itineraries,
)
from logging_config import configure_logging
from repository import FlightRepository, RepositoryError, build_engine
from schemas import (
    CABIN_CLASS_LABELS,
    SORT_LABELS,
    STOPS_LABELS,
    TRIP_TYPE_LABELS,
    CabinClass,
    FlightSearchCriteria,
    FlightSearchResponse,
    MultiCityLeg,
    NormalizedItinerary,
    SortOption,
    StopsFilter,
    TripType,
)
from serpapi_client import SerpApiClient, SerpApiError
from ui_components import (
    format_money,
    paginate_items,
    render_airport_selector,
    render_booking_options_panel,
    render_freshness_banner,
    render_itinerary_card,
    render_price_insights,
)
from validators import (
    SUPPORTED_CURRENCIES,
    SUPPORTED_LANGUAGES,
    SUPPORTED_REGIONS,
    ValidationError,
    validate_filters,
    validate_max_price,
    validate_search_criteria,
)


st.set_page_config(
    page_title="Flight Search Intelligence Platform",
    page_icon="✈️",
    layout="wide",
)


@st.cache_resource
def get_runtime_dependencies() -> tuple[
    AppConfig,
    FlightRepository | None,
    FlightSearchService,
    AuthService | None,
    str | None,
]:
    """Initialize configuration, logging, DB repository, and service layer once per server process."""
    config = load_config()
    configure_logging(
        level=config.log_level,
        log_to_file=config.log_to_file,
        log_file_path=config.log_file_path,
    )

    repository: FlightRepository | None = None
    db_init_error: str | None = None
    if config.has_database_config:
        try:
            engine = build_engine(config.build_sqlalchemy_url())
            repository = FlightRepository(engine)
            healthy, msg = repository.health_check()
            if not healthy:
                db_init_error = msg
                repository = None
        except (ConfigurationError, Exception) as exc:
            db_init_error = f"Database initialization deferred: {exc}"
            repository = None
    else:
        db_init_error = "Database credentials not configured in .env or Streamlit secrets; running in stateless mode."

    client = SerpApiClient(
        api_key=config.serpapi_api_key,
        base_url=config.serpapi_base_url,
        timeout_seconds=config.serpapi_timeout_seconds,
        deep_search_timeout_seconds=config.serpapi_deep_search_timeout_seconds,
        max_retries=config.serpapi_max_retries,
    )
    service = FlightSearchService(
        client=client,
        repository=repository,
        search_cache=TTLCache(ttl_seconds=config.cache_ttl_seconds),
        booking_cache=TTLCache(ttl_seconds=min(300, config.cache_ttl_seconds)),
        max_watch_checks_per_hour=config.max_price_watch_checks_per_hour,
    )
    auth_service = AuthService(repository) if repository is not None else None
    return config, repository, service, auth_service, db_init_error


def _init_session_state() -> None:
    defaults: dict[str, Any] = {
        "active_response": None,
        "active_criteria": None,
        "selected_compare_keys": [],
        "booking_results_by_key": {},
        "multi_city_leg_history": [],
        "last_error": None,
        "current_user": None,
        "prefill_origin": "MAA",
        "prefill_destination": "DEL",
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


def _toggle_compare_key(itin_key: str, selected: bool) -> None:
    keys: list[str] = list(st.session_state["selected_compare_keys"])
    if selected and itin_key not in keys:
        keys.append(itin_key)
    elif not selected and itin_key in keys:
        keys.remove(itin_key)
    st.session_state["selected_compare_keys"] = keys


def _run_search_and_store(
    service: FlightSearchService,
    criteria: FlightSearchCriteria,
    *,
    bypass_cache: bool = False,
) -> None:
    user = st.session_state.get("current_user")
    user_id = int(user["user_id"]) if user else None
    st.session_state["last_error"] = None
    try:
        with st.spinner("Searching flights via SerpAPI Google Flights..."):
            response = service.execute_search(
                criteria,
                bypass_cache=bypass_cache,
                user_id=user_id,
            )
        st.session_state["active_response"] = response
        st.session_state["active_criteria"] = criteria
        st.session_state["selected_compare_keys"] = []
        st.session_state["booking_results_by_key"] = {}
    except SerpApiError as exc:
        st.session_state["last_error"] = {
            "message": str(exc),
            "category": exc.status_category,
            "retryable": exc.retryable,
            "criteria": criteria,
        }


def _handle_next_leg_selection(
    service: FlightSearchService,
    selected_itin: NormalizedItinerary,
) -> None:
    base_criteria: FlightSearchCriteria | None = st.session_state.get("active_criteria")
    if base_criteria is None or not selected_itin.departure_token:
        return

    next_criteria = FlightSearchCriteria(
        trip_type=base_criteria.trip_type,
        origin=base_criteria.origin,
        destination=base_criteria.destination,
        outbound_date=base_criteria.outbound_date,
        return_date=base_criteria.return_date,
        multi_city_legs=base_criteria.multi_city_legs,
        passengers=base_criteria.passengers,
        cabin_class=base_criteria.cabin_class,
        currency=base_criteria.currency,
        hl=base_criteria.hl,
        gl=base_criteria.gl,
        filters=base_criteria.filters,
        departure_token=selected_itin.departure_token,
    )
    st.session_state["multi_city_leg_history"].append(
        f"{selected_itin.primary_airline} ({selected_itin.departure_airport}→{selected_itin.arrival_airport})"
    )
    _run_search_and_store(service, next_criteria)
    st.rerun()


def _handle_booking_lookup(
    service: FlightSearchService,
    itin: NormalizedItinerary,
) -> None:
    criteria: FlightSearchCriteria | None = st.session_state.get("active_criteria")
    response: FlightSearchResponse | None = st.session_state.get("active_response")
    if criteria is None:
        return
    try:
        with st.spinner("Retrieving live booking options..."):
            result = service.lookup_booking_options(
                criteria,
                itin,
                search_id=response.search_id if response else None,
            )
        st.session_state["booking_results_by_key"][itin.itinerary_key] = result.options
    except (SerpApiError, ValueError) as exc:
        st.error(f"Booking option lookup failed: {exc}")


def _render_sidebar(
    config: AppConfig,
    repository: FlightRepository | None,
    auth_service: AuthService | None,
    db_init_error: str | None,
) -> None:
    with st.sidebar:
        st.header("Platform Status")
        if config.has_serpapi_key:
            st.success("SerpAPI Key: Configured")
        else:
            st.error("SerpAPI Key: Missing / Placeholder")
            st.caption(
                "Create `.env` from `.env.example` (or `.streamlit/secrets.toml`) and set `SERPAPI_API_KEY`."
            )

        if repository is not None:
            st.success("MySQL Persistence: Connected")
        else:
            st.warning(db_init_error or "MySQL Persistence: Unavailable")

        if st.button("Reload Configuration", width="stretch"):
            get_runtime_dependencies.clear()
            st.rerun()

        st.divider()
        st.subheader("Account (Optional)")
        if auth_service is None:
            st.caption("Connect MySQL to enable saved-account login.")
        elif st.session_state["current_user"]:
            user = st.session_state["current_user"]
            st.info(f"Signed in as **{user['username']}** (`{user['role']}`)")
            if st.button("Sign out", width="stretch"):
                st.session_state["current_user"] = None
                st.rerun()
        else:
            auth_mode = st.radio("Account action", ["Sign in", "Register"], horizontal=True)
            username = st.text_input("Username", key="auth_user")
            email = st.text_input("Email", key="auth_email") if auth_mode == "Register" else ""
            password = st.text_input("Password", type="password", key="auth_pw")
            if st.button(auth_mode, width="stretch"):
                try:
                    if auth_mode == "Register":
                        auth_service.register_user(
                            username=username, email=email, password=password
                        )
                        st.success("Account created. Please sign in.")
                    else:
                        user_info = auth_service.authenticate(
                            username=username, password=password
                        )
                        st.session_state["current_user"] = user_info
                        st.rerun()
                except (AuthError, RepositoryError) as exc:
                    st.error(str(exc))

        st.divider()
        st.caption(
            "Default currency: **INR (Indian Rupees)**. "
            "No payment-card details are collected or stored."
        )


def _render_search_tab(
    config: AppConfig,
    service: FlightSearchService,
    repository: FlightRepository | None,
) -> None:
    st.subheader("Flight Discovery & Intelligence Search")

    trip_choice = st.radio(
        "Trip Type",
        options=[TripType.ONE_WAY, TripType.ROUND_TRIP, TripType.MULTI_CITY],
        format_func=lambda t: TRIP_TYPE_LABELS[t],
        horizontal=True,
    )

    today = date.today()
    default_out = today + timedelta(days=14)
    default_ret = today + timedelta(days=21)

    origin = ""
    destination = ""
    outbound_date: date | None = default_out
    return_date: date | None = None
    multi_legs: list[MultiCityLeg] = []

    if trip_choice == TripType.MULTI_CITY:
        leg_count = int(st.number_input("Number of Multi-City Legs", min_value=2, max_value=5, value=2))
        for idx in range(leg_count):
            c1, c2, c3 = st.columns([2, 2, 2])
            with c1:
                leg_dep = render_airport_selector(
                    f"Leg {idx + 1} Origin",
                    default_iata="MAA" if idx == 0 else "DEL",
                    key_prefix=f"mc_dep_{idx}",
                )
            with c2:
                leg_arr = render_airport_selector(
                    f"Leg {idx + 1} Destination",
                    default_iata="DEL" if idx == 0 else "BOM",
                    key_prefix=f"mc_arr_{idx}",
                )
            with c3:
                leg_dt = st.date_input(
                    f"Leg {idx + 1} Date",
                    value=today + timedelta(days=14 + idx * 3),
                    min_value=today,
                    key=f"mc_date_{idx}",
                )
            multi_legs.append(
                MultiCityLeg(departure_id=leg_dep, arrival_id=leg_arr, travel_date=leg_dt)
            )
    else:
        r1, r2, r3, r4 = st.columns([2, 2, 1.5, 1.5])
        with r1:
            origin = render_airport_selector(
                "Origin Airport",
                default_iata=st.session_state["prefill_origin"],
                key_prefix="main_origin",
            )
        with r2:
            destination = render_airport_selector(
                "Destination Airport",
                default_iata=st.session_state["prefill_destination"],
                key_prefix="main_dest",
            )
        with r3:
            outbound_date = st.date_input(
                "Outbound Date",
                value=default_out,
                min_value=today,
            )
        with r4:
            if trip_choice == TripType.ROUND_TRIP:
                return_date = st.date_input(
                    "Return Date",
                    value=default_ret,
                    min_value=outbound_date or today,
                )
            else:
                st.text_input("Return Date", value="Not applicable (One-way)", disabled=True)

    p1, p2, p3, p4, p5 = st.columns(5)
    adults = int(p1.number_input("Adults", min_value=1, max_value=9, value=1))
    children = int(p2.number_input("Children", min_value=0, max_value=8, value=0))
    infants_seat = int(p3.number_input("Infants (Seat)", min_value=0, max_value=4, value=0))
    infants_lap = int(p4.number_input("Infants (Lap)", min_value=0, max_value=4, value=0))
    cabin_class = p5.selectbox(
        "Cabin Class",
        options=list(CabinClass),
        format_func=lambda c: CABIN_CLASS_LABELS[c],
    )

    l1, l2, l3, l4 = st.columns(4)
    currency_idx = (
        SUPPORTED_CURRENCIES.index(config.default_currency)
        if config.default_currency in SUPPORTED_CURRENCIES
        else 0
    )
    currency = l1.selectbox("Currency", options=list(SUPPORTED_CURRENCIES), index=currency_idx)
    hl = l2.selectbox(
        "Language (hl)",
        options=list(SUPPORTED_LANGUAGES.keys()),
        format_func=lambda code: f"{code} — {SUPPORTED_LANGUAGES[code]}",
    )
    gl = l3.selectbox(
        "Region (gl)",
        options=list(SUPPORTED_REGIONS.keys()),
        format_func=lambda code: f"{code} — {SUPPORTED_REGIONS[code]}",
    )
    sort_by = l4.selectbox(
        "API Sort Order",
        options=list(SortOption),
        format_func=lambda s: SORT_LABELS[s],
    )

    with st.expander("Advanced Search Filters & Deep Search"):
        f1, f2, f3, f4 = st.columns(4)
        stops = f1.selectbox(
            "Stops",
            options=list(StopsFilter),
            format_func=lambda s: STOPS_LABELS[s],
        )
        max_price_raw = f2.text_input(f"Max Price ({currency})", placeholder="e.g., 15000")
        bags = int(f3.number_input("Carry-on Bags", min_value=0, max_value=9, value=0))
        max_duration_val = int(
            f4.number_input("Max Total Duration (min, 0=any)", min_value=0, max_value=3000, value=0)
        )

        a1, a2, a3 = st.columns(3)
        airline_mode = a1.radio(
            "Airline Filter Mode",
            ["None", "Include only", "Exclude"],
            horizontal=True,
        )
        airline_codes_raw = a2.text_input(
            "Airline IATA Codes (comma-separated)",
            placeholder="e.g., AI, 6E, UK",
            disabled=(airline_mode == "None"),
        )
        exclude_conns_raw = a3.text_input(
            "Exclude Connection Airports (IATA)",
            placeholder="e.g., BOM, HYD",
        )

        t1, t2, t3 = st.columns(3)
        use_outbound_window = t1.checkbox("Filter outbound departure hours")
        outbound_window = (
            t1.slider("Outbound hour range", 0, 24, (6, 22), disabled=not use_outbound_window)
            if use_outbound_window
            else None
        )
        use_return_window = t2.checkbox(
            "Filter return departure hours",
            disabled=(trip_choice != TripType.ROUND_TRIP),
        )
        return_window = (
            t2.slider("Return hour range", 0, 24, (6, 22), disabled=not use_return_window)
            if (use_return_window and trip_choice == TripType.ROUND_TRIP)
            else None
        )
        use_layover = t3.checkbox("Filter layover duration (minutes)")
        layover_window = (
            t3.slider("Layover min–max (minutes)", 30, 720, (45, 240), disabled=not use_layover)
            if use_layover
            else None
        )

        e1, e2, e3 = st.columns(3)
        emissions_less_only = e1.checkbox("Lower carbon emissions only")
        deep_search = e2.checkbox("Enable Deep Search (slower, deeper scrape)")
        bypass_cache = e3.checkbox("Bypass response cache (forces live API call)")
        if deep_search:
            st.caption(
                "Deep Search increases latency (up to ~45s) and triggers a heavier SerpAPI query."
            )

    btn_col1, btn_col2 = st.columns([2, 1])
    search_clicked = btn_col1.button("Search Flights", type="primary", width="stretch")
    save_route_clicked = btn_col2.button(
        "Save Route to Favourites",
        width="stretch",
        disabled=(trip_choice == TripType.MULTI_CITY or repository is None),
    )

    if save_route_clicked and repository is not None and trip_choice != TripType.MULTI_CITY:
        try:
            user = st.session_state.get("current_user")
            repository.save_route(
                origin=origin,
                destination=destination,
                trip_type=int(trip_choice),
                cabin_class=int(cabin_class),
                currency=currency,
                label=f"{origin} → {destination} ({TRIP_TYPE_LABELS[trip_choice]})",
                user_id=int(user["user_id"]) if user else None,
            )
            st.success(f"Saved route {origin} → {destination} to favourites.")
        except Exception as exc:
            st.error(f"Could not save route: {exc}")

    if search_clicked:
        try:
            st.session_state["multi_city_leg_history"] = []
            include_airlines = airline_codes_raw if airline_mode == "Include only" else None
            exclude_airlines = airline_codes_raw if airline_mode == "Exclude" else None

            filters = validate_filters(
                trip_type=trip_choice,
                stops=stops,
                sort_by=sort_by,
                max_price=max_price_raw or None,
                include_airlines=include_airlines,
                exclude_airlines=exclude_airlines,
                bags=bags if bags > 0 else None,
                outbound_times=outbound_window,
                return_times=return_window,
                layover_duration=layover_window,
                exclude_conns=exclude_conns_raw or None,
                max_duration=max_duration_val if max_duration_val > 0 else None,
                emissions_less_only=emissions_less_only,
                deep_search=deep_search,
            )
            criteria = validate_search_criteria(
                trip_type=trip_choice,
                origin=origin,
                destination=destination,
                outbound_date=outbound_date,
                return_date=return_date,
                multi_city_legs=multi_legs,
                adults=adults,
                children=children,
                infants_in_seat=infants_seat,
                infants_on_lap=infants_lap,
                cabin_class=cabin_class,
                currency=currency,
                hl=hl,
                gl=gl,
                filters=filters,
            )
            _run_search_and_store(service, criteria, bypass_cache=bypass_cache)
        except ValidationError as exc:
            st.error(f"Validation Error: {exc}")

    last_error = st.session_state.get("last_error")
    if last_error:
        st.error(f"[{last_error['category']}] {last_error['message']}")
        if last_error.get("retryable"):
            if st.button("Retry Last Search", type="secondary"):
                _run_search_and_store(service, last_error["criteria"], bypass_cache=True)
                st.rerun()

    response: FlightSearchResponse | None = st.session_state.get("active_response")
    if response is None:
        st.info("Configure your search parameters above and click **Search Flights** to view structured itineraries.")
        return

    render_freshness_banner(response.retrieved_at_utc, from_cache=response.from_cache)

    leg_history: list[str] = st.session_state.get("multi_city_leg_history", [])
    if leg_history:
        st.success("Selected legs: " + " → ".join(leg_history))

    render_price_insights(response.price_insights)

    all_itins = response.all_itineraries
    if not all_itins:
        st.warning(
            "No matching flights were returned for this route/date/filter combination. "
            "Try relaxing stops, price, or time window filters."
        )
        return

    st.divider()
    st.subheader(f"Results ({len(all_itins)} itineraries found)")

    rc1, rc2, rc3, rc4, rc5 = st.columns(5)
    client_sort = rc1.selectbox(
        "Sort displayed results",
        options=list(SortOption),
        format_func=lambda s: SORT_LABELS[s],
        key="client_sort_select",
    )
    group_filter = rc2.selectbox(
        "Result Group",
        options=["All", "best_flights", "other_flights"],
        format_func=lambda g: {"All": "All Groups", "best_flights": "Best Flights", "other_flights": "Other Flights"}[g],
    )
    client_max_stops = rc3.selectbox(
        "Max Stops (View)",
        options=[-1, 0, 1, 2],
        format_func=lambda s: "Any" if s == -1 else ("Nonstop" if s == 0 else f"<= {s} stops"),
    )
    client_airline = rc4.text_input("Filter by Airline name", placeholder="e.g., IndiGo")
    client_low_co2 = rc5.checkbox("Lower CO2 only", key="client_low_co2")

    displayed = filter_and_sort_itineraries(
        all_itins,
        sort_by=client_sort,
        max_stops=None if client_max_stops == -1 else client_max_stops,
        airline_filter=client_airline or None,
        result_group=None if group_filter == "All" else group_filter,
        lower_emissions_only=client_low_co2,
    )

    if not displayed:
        st.info("No itineraries match the current client-side view filters.")
        return

    selected_keys: set[str] = set(st.session_state.get("selected_compare_keys", []))
    booking_map: dict[str, Any] = st.session_state.get("booking_results_by_key", {})

    next_leg_label = (
        "Select Outbound & Load Return Flights"
        if response.criteria.trip_type == TripType.ROUND_TRIP
        else "Select Leg & Load Next Leg"
    )

    page_items, start_idx = paginate_items(displayed, key_prefix="live_results", default_page_size=10)
    for offset, itin in enumerate(page_items, start=1):
        render_itinerary_card(
            itin,
            index=start_idx + offset,
            selected_for_compare=(itin.itinerary_key in selected_keys),
            on_toggle_compare=_toggle_compare_key,
            on_select_next_leg=(
                lambda selected_itin: _handle_next_leg_selection(service, selected_itin)
            )
            if itin.departure_token
            else None,
            next_leg_button_label=next_leg_label,
            on_lookup_booking=(
                lambda selected_itin: _handle_booking_lookup(service, selected_itin)
            ),
            booking_options=booking_map.get(itin.itinerary_key),
            key_scope="live",
        )


def _render_compare_tab() -> None:
    st.subheader("Side-by-Side Itinerary Comparison")
    response: FlightSearchResponse | None = st.session_state.get("active_response")
    if response is None or not response.all_itineraries:
        st.info("Run a search first and select at least 3 itineraries to compare them side-by-side.")
        return

    selected_keys: list[str] = st.session_state.get("selected_compare_keys", [])
    by_key = {itin.itinerary_key: itin for itin in response.all_itineraries}
    selected_itins = [by_key[k] for k in selected_keys if k in by_key]

    if len(selected_itins) < 3:
        st.warning(
            f"Currently selected: **{len(selected_itins)}** itinerary(s). "
            "Check **Compare itinerary** on at least **3** results in the Search tab to unlock full comparison."
        )
        if not selected_itins:
            return

    rows = build_comparison_rows(selected_itins)
    df = pd.DataFrame(rows)
    st.table(df)

    numeric_rows = [
        {
            "Option": f"{r['Key']} ({r['Airlines']})",
            "Price": float(r["Price"]) if r["Price"] != "N/A" else None,
            "Duration (min)": r["Total Duration (min)"],
        }
        for r in rows
        if r["Price"] != "N/A" and r["Total Duration (min)"] is not None
    ]
    if numeric_rows:
        chart_df = pd.DataFrame(numeric_rows)
        c1, c2 = st.columns(2)
        c1.markdown("**Price Comparison**")
        c1.bar_chart(chart_df.set_index("Option")["Price"])
        c2.markdown("**Duration Comparison (Minutes)**")
        c2.bar_chart(chart_df.set_index("Option")["Duration (min)"])


def _render_history_tab(
    config: AppConfig,
    repository: FlightRepository | None,
    service: FlightSearchService,
) -> None:
    st.subheader("Persisted Search History")
    if repository is None:
        st.warning("Connect MySQL to inspect stored search history.")
        return

    user = st.session_state.get("current_user")
    user_id = int(user["user_id"]) if user else None
    history = repository.list_recent_searches(limit=30, user_id=user_id)
    if not history:
        st.info("No persisted searches found yet.")
        return

    hist_df = pd.DataFrame(history)
    st.table(hist_df)

    search_ids: list[int | None] = [None, *[int(h["search_id"]) for h in history]]
    chosen_id = st.selectbox(
        "Inspect stored search details",
        options=search_ids,
        format_func=lambda sid: "— Select a past search to inspect —"
        if sid is None
        else next(
            (
                f"#{sid} · {h['origin']} → {h['destination']} ({h['outbound_date']}) · "
                f"{h['status']} ({h['result_count']} results)"
                for h in history
                if h["search_id"] == sid
            ),
            str(sid),
        ),
    )

    if chosen_id is not None:
        header, itins = repository.load_search_itineraries(int(chosen_id))
        if header:
            render_freshness_banner(
                header["searched_at"],
                from_cache=True,
                label="Stored historical snapshot",
            )
            if not itins:
                st.info("This search returned 0 itineraries.")
            else:
                hist_page, hist_start = paginate_items(
                    itins, key_prefix=f"hist_{chosen_id}", default_page_size=10
                )
                for offset, itin in enumerate(hist_page, start=1):
                    render_itinerary_card(
                        itin,
                        index=hist_start + offset,
                        selected_for_compare=False,
                        on_toggle_compare=lambda _k, _v: None,
                        on_lookup_booking=(
                            lambda selected_itin: _handle_booking_lookup(service, selected_itin)
                        )
                        if st.session_state.get("active_criteria")
                        else None,
                        booking_options=st.session_state.get("booking_results_by_key", {}).get(
                            itin.itinerary_key
                        ),
                        key_scope=f"hist_{chosen_id}",
                    )

    with st.expander("Data Retention & Cleanup Policy"):
        st.caption(
            f"Configured retention policy: **{config.search_history_retention_days} days** for searches, "
            f"**{config.raw_audit_retention_days} days** for API audit events."
        )
        if st.button("Run Retention Cleanup Now"):
            purged = repository.purge_expired_records(
                search_retention_days=config.search_history_retention_days,
                audit_retention_days=config.raw_audit_retention_days,
            )
            st.success(
                f"Cleanup complete: deleted {purged['deleted_searches']} expired search(es) and "
                f"{purged['deleted_audits']} expired audit row(s)."
            )


def _render_analytics_tab(repository: FlightRepository | None) -> None:
    st.subheader("Observed Fare Trends & Carbon Emission Analytics")
    if repository is None:
        st.warning("Connect MySQL to visualize historical fare and carbon observations.")
        return

    c1, c2, c3 = st.columns(3)
    origin_f = c1.text_input("Filter Origin IATA (optional)", max_chars=3).strip().upper() or None
    dest_f = c2.text_input("Filter Destination IATA (optional)", max_chars=3).strip().upper() or None
    curr_f = c3.selectbox("Currency", options=["All", *SUPPORTED_CURRENCIES])
    observations = repository.get_fare_observations(
        origin=origin_f,
        destination=dest_f,
        currency=None if curr_f == "All" else curr_f,
    )

    summary = summarize_observed_fares(observations)
    st.info(summary["note"])
    if summary["count"] == 0:
        return

    m1, m2, m3, m4 = st.columns(4)
    curr = summary["currency"] or "INR"
    m1.metric("Observed Itineraries", summary["count"])
    m2.metric("Min Observed Fare", format_money(summary["min_price"], curr))
    m3.metric("Max Observed Fare", format_money(summary["max_price"], curr))
    m4.metric("Average Observed Fare", format_money(summary["avg_price"], curr))

    obs_df = pd.DataFrame(observations)
    obs_df["total_price_num"] = obs_df["total_price"].astype(float)
    obs_df["route"] = obs_df["origin"] + " → " + obs_df["destination"]

    chart = (
        alt.Chart(obs_df)
        .mark_circle(size=70)
        .encode(
            x=alt.X("searched_at:T", title="Observed At (UTC)"),
            y=alt.Y("total_price_num:Q", title=f"Observed Price ({curr})"),
            color="route:N",
            tooltip=["route", "outbound_date", "airlines_summary", "total_price_num", "stops_count"],
        )
        .interactive()
    )
    st.altair_chart(chart, width="stretch")

    carbon_df = obs_df.dropna(subset=["carbon_this_flight_grams"])
    if not carbon_df.empty:
        st.markdown("**Observed Carbon Emissions (grams CO2)**")
        st.bar_chart(carbon_df.groupby("airlines_summary")["carbon_this_flight_grams"].mean())


def _render_saved_and_watch_tab(
    repository: FlightRepository | None,
    service: FlightSearchService,
) -> None:
    st.subheader("Saved Routes & Opt-In Price Watch")
    if repository is None:
        st.warning("Connect MySQL to manage saved routes and price watches.")
        return

    user = st.session_state.get("current_user")
    user_id = int(user["user_id"]) if user else None

    st.markdown("### Saved Routes")
    saved = repository.list_saved_routes(user_id=user_id)
    if not saved:
        st.info("No saved routes yet. Use **Save Route to Favourites** on the Search tab.")
    else:
        for route in saved:
            col1, col2, col3 = st.columns([4, 2, 1])
            col1.write(
                f"**{route['origin_iata']} → {route['destination_iata']}** "
                f"({route['currency']}, {route['label'] or 'Favourite'})"
            )
            if col2.button("Load in Search", key=f"load_sr_{route['saved_route_id']}"):
                st.session_state["prefill_origin"] = route["origin_iata"]
                st.session_state["prefill_destination"] = route["destination_iata"]
                st.success("Route loaded into Search tab inputs.")
            if col3.button("Remove", key=f"del_sr_{route['saved_route_id']}"):
                repository.delete_saved_route(int(route["saved_route_id"]))
                st.rerun()

    st.divider()
    st.markdown("### Opt-In Price Watch Subscriptions")
    with st.form("create_watch_form"):
        w1, w2, w3, w4, w5 = st.columns(5)
        w_orig = w1.text_input("Origin IATA", value="MAA", max_chars=3)
        w_dest = w2.text_input("Destination IATA", value="DEL", max_chars=3)
        w_date = w3.date_input("Travel Date", value=date.today() + timedelta(days=14), min_value=date.today())
        w_curr = w4.selectbox("Currency", options=list(SUPPORTED_CURRENCIES), index=0)
        w_target = w5.text_input("Target Price", value="6000")
        w_email = st.text_input("Optional alert email (opt-in)", placeholder="user@example.com")
        submitted = st.form_submit_button("Create Price Watch")
        if submitted:
            try:
                criteria = validate_search_criteria(
                    trip_type=TripType.ONE_WAY,
                    origin=w_orig,
                    destination=w_dest,
                    outbound_date=w_date,
                    currency=w_curr,
                )
                target_dec = validate_max_price(w_target)
                if target_dec is None:
                    raise ValidationError("Target price is required.")
                repository.create_price_watch(
                    origin=criteria.origin,
                    destination=criteria.destination,
                    outbound_date=w_date,
                    return_date=None,
                    trip_type=int(TripType.ONE_WAY),
                    cabin_class=int(CabinClass.ECONOMY),
                    currency=criteria.currency,
                    target_price=target_dec,
                    notify_email=w_email or None,
                    user_id=user_id,
                )
                st.success("Price watch created.")
                st.rerun()
            except ValidationError as exc:
                st.error(str(exc))

    watches = repository.list_price_watches(user_id=user_id)
    for watch in watches:
        with st.container(border=True):
            wc1, wc2, wc3, wc4 = st.columns([3, 2, 2, 2])
            wc1.markdown(
                f"**{watch['origin_iata']} → {watch['destination_iata']}** on `{watch['outbound_date']}` "
                f"(Target: {format_money(Decimal(str(watch['target_price'])), watch['currency'])})"
            )
            last_obs = (
                format_money(Decimal(str(watch["last_observed_price"])), watch["currency"])
                if watch["last_observed_price"] is not None
                else "Not checked yet"
            )
            wc2.write(f"Last observed: **{last_obs}**")
            if wc3.button("Check Now (Live API)", key=f"chk_w_{watch['watch_id']}"):
                try:
                    criteria = validate_search_criteria(
                        trip_type=TripType(watch["trip_type"]),
                        origin=watch["origin_iata"],
                        destination=watch["destination_iata"],
                        outbound_date=watch["outbound_date"],
                        return_date=watch["return_date"],
                        cabin_class=CabinClass(watch["cabin_class"]),
                        currency=watch["currency"],
                    )
                    res = service.check_price_watch(
                        watch_id=int(watch["watch_id"]),
                        criteria=criteria,
                        target_price=Decimal(str(watch["target_price"])),
                    )
                    if res["alert_triggered"]:
                        st.success(
                            f"Target met! Lowest observed: {format_money(res['lowest_observed'], watch['currency'])}"
                        )
                    else:
                        st.info(
                            f"Checked. Lowest observed: {format_money(res['lowest_observed'], watch['currency'])}"
                        )
                except (RateLimitExceededError, SerpApiError, ValidationError) as exc:
                    st.error(str(exc))
            if wc4.button("Delete Watch", key=f"del_w_{watch['watch_id']}"):
                repository.delete_price_watch(int(watch["watch_id"]))
                st.rerun()


def _render_operations_tab(
    config: AppConfig,
    repository: FlightRepository | None,
    service: FlightSearchService,
) -> None:
    st.subheader("Operational Telemetry & Health Checks")
    h1, h2, h3 = st.columns(3)
    h1.metric("Target Database", config.masked_database_target())
    h2.metric("In-Memory Cache Entries", service.search_cache.size())
    if h3.button("Clear Search & Booking Cache"):
        service.search_cache.clear()
        service.booking_cache.clear()
        st.success("Caches cleared.")

    if repository is None:
        st.info("Connect MySQL to view persisted API volume, latency, error rate, and cache hit rate metrics.")
        return

    metrics = repository.get_operational_metrics()
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Total Tracked Calls", metrics["total_calls"])
    m2.metric("Cache Hit Rate", f"{metrics['cache_hit_rate_pct']}%")
    m3.metric("Error Rate", f"{metrics['error_rate_pct']}%")
    m4.metric("Average API Latency", f"{metrics['avg_latency_ms']} ms")

    if metrics["recent_events"]:
        st.markdown("**Recent API Audit Events (Secrets Redacted)**")
        st.table(pd.DataFrame(metrics["recent_events"]))


def main() -> None:
    _init_session_state()
    config, repository, service, auth_service, db_init_error = get_runtime_dependencies()

    st.title("✈️ Flight Search Intelligence Platform")
    st.caption(
        "Production-oriented flight discovery, multi-segment itinerary normalization, comparison, "
        "token-based booking lookup, and MySQL analytics powered by SerpAPI Google Flights."
    )

    _render_sidebar(config, repository, auth_service, db_init_error)

    sections = [
        "Search & Results",
        "Compare Itineraries",
        "Search History",
        "Fare & Carbon Analytics",
        "Saved Routes & Price Watch",
        "Operations & Health",
    ]
    active_section = st.radio(
        "Navigation",
        options=sections,
        horizontal=True,
        label_visibility="collapsed",
        key="active_section",
    )
    st.divider()

    if active_section == "Search & Results":
        _render_search_tab(config, service, repository)
    elif active_section == "Compare Itineraries":
        _render_compare_tab()
    elif active_section == "Search History":
        _render_history_tab(config, repository, service)
    elif active_section == "Fare & Carbon Analytics":
        _render_analytics_tab(repository)
    elif active_section == "Saved Routes & Price Watch":
        _render_saved_and_watch_tab(repository, service)
    elif active_section == "Operations & Health":
        _render_operations_tab(config, repository, service)


if __name__ == "__main__":
    main()
