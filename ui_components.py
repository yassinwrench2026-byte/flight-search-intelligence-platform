"""Reusable Streamlit presentation helpers for itineraries, insights, and booking options."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Callable

import pandas as pd
import streamlit as st

from airport_data import AIRPORT_BY_IATA, CURATED_AIRPORTS, format_airport_label
from schemas import (
    BookingOption,
    CarbonEmissions,
    NormalizedItinerary,
    PriceInsights,
)


def format_money(amount: Decimal | None, currency: str) -> str:
    """Format monetary values cleanly with ISO currency code."""
    if amount is None:
        return f"Price unavailable ({currency})"
    symbol_map = {
        "INR": "₹",
        "USD": "$",
        "EUR": "€",
        "GBP": "£",
        "JPY": "¥",
    }
    symbol = symbol_map.get(currency.upper(), f"{currency.upper()} ")
    return f"{symbol}{amount:,.2f} {currency.upper()}"


def format_duration(minutes: int | None) -> str:
    """Convert total minutes to human-readable 'Xh Ym' string."""
    if minutes is None:
        return "N/A"
    hours, rem = divmod(max(0, minutes), 60)
    if hours == 0:
        return f"{rem}m"
    return f"{hours}h {rem:02d}m"


def format_carbon(carbon: CarbonEmissions | None) -> str:
    """Format returned carbon emissions without fabricating missing fields."""
    if carbon is None or carbon.this_flight_grams is None:
        return "Not reported"
    kg = carbon.this_flight_grams / 1000
    if carbon.difference_percent is not None:
        return f"{kg:.1f} kg CO2 ({carbon.difference_percent:+d}% vs typical)"
    return f"{kg:.1f} kg CO2"


def render_freshness_banner(retrieved_at: datetime, *, from_cache: bool, label: str = "Live retrieval") -> None:
    """Display retrieval timestamp and non-guarantee fare freshness disclaimer."""
    ts_utc = retrieved_at.replace(tzinfo=timezone.utc) if retrieved_at.tzinfo is None else retrieved_at.astimezone(timezone.utc)
    source_tag = "Cached snapshot" if from_cache else label
    st.info(
        f"**{source_tag}** at `{ts_utc.strftime('%Y-%m-%d %H:%M:%S UTC')}`. "
        "Displayed fares and seat availability are snapshots from SerpAPI/Google Flights and are not guaranteed to remain bookable."
    )


def render_airport_selector(label: str, *, default_iata: str, key_prefix: str) -> str:
    """Airport autocomplete selector backed by curated directory with manual IATA override."""
    options = [format_airport_label(a) for a in CURATED_AIRPORTS]
    custom_option = "Other IATA code (enter manually)"
    all_choices = options + [custom_option]

    default_idx = 0
    if default_iata in AIRPORT_BY_IATA:
        target_label = format_airport_label(AIRPORT_BY_IATA[default_iata])
        if target_label in all_choices:
            default_idx = all_choices.index(target_label)

    selected = st.selectbox(label, options=all_choices, index=default_idx, key=f"{key_prefix}_select")
    if selected == custom_option:
        return st.text_input(
            f"{label} (3-letter IATA)",
            value=default_iata,
            max_chars=3,
            key=f"{key_prefix}_manual",
        ).strip().upper()
    return selected.split("|", 1)[0].strip().upper()


def render_price_insights(insights: PriceInsights | None) -> None:
    """Render Google Flights price_insights only when returned."""
    if insights is None:
        return
    with st.container(border=True):
        st.subheader("Market Price Insights")
        cols = st.columns(3)
        cols[0].metric(
            "Lowest Observed Fare",
            format_money(insights.lowest_price, insights.currency),
        )
        cols[1].metric(
            "Price Level",
            (insights.price_level or "Not reported").title(),
        )
        if insights.typical_price_range:
            low, high = insights.typical_price_range
            cols[2].metric(
                "Typical Price Range",
                f"{format_money(low, insights.currency)} – {format_money(high, insights.currency)}",
            )
        else:
            cols[2].metric("Typical Price Range", "Not reported")

        if insights.price_history:
            with st.expander("View Price History Trend"):
                hist_df = pd.DataFrame(
                    [
                        {
                            "Date": datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d"),
                            "Price": float(val),
                        }
                        for ts, val in insights.price_history
                    ]
                )
                st.caption("Price history returned by Google Flights:")
                st.line_chart(hist_df.set_index("Date")["Price"])


def render_booking_options_panel(options: tuple[BookingOption, ...]) -> None:
    """Display retrieved booking options with mandatory non-purchase disclosure."""
    st.warning(
        "**Important Notice:** This platform does **not** book, reserve, or issue tickets and does not collect payment details. "
        "Clicking a provider link opens an external third-party website outside this application."
    )
    if not options:
        st.info("No booking options were supplied by the API for this token.")
        return

    for idx, opt in enumerate(options, start=1):
        with st.container(border=True):
            c1, c2, c3 = st.columns([3, 2, 2])
            title = f"{idx}. {opt.provider_name}"
            if opt.option_title:
                title += f" — {opt.option_title}"
            if opt.is_split_ticket:
                title += " (Split ticket)"
            c1.markdown(f"**{title}**")
            c2.markdown(f"**{format_money(opt.price, opt.currency)}**")
            if opt.booking_url:
                c3.link_button("Visit Provider (External)", opt.booking_url, width="stretch")
            else:
                c3.caption("URL not supplied by API")

            details: list[str] = []
            if opt.baggage_prices:
                details.append("Baggage: " + "; ".join(opt.baggage_prices))
            if opt.extensions:
                details.append("Notes: " + "; ".join(opt.extensions))
            if details:
                st.caption(" | ".join(details))


def paginate_items(items: list[Any], *, key_prefix: str, default_page_size: int = 10) -> tuple[list[Any], int]:
    """Slice a list into pages to keep browser DOM rendering fast and crash-free."""
    total = len(items)
    if total == 0:
        return [], 0

    c1, c2, c3 = st.columns([2, 2, 3])
    page_size = int(
        c1.selectbox(
            "Results per page",
            options=[10, 20, 50],
            index=[10, 20, 50].index(default_page_size) if default_page_size in (10, 20, 50) else 0,
            key=f"{key_prefix}_page_size",
        )
    )
    total_pages = max(1, (total + page_size - 1) // page_size)
    page_num = int(
        c2.number_input(
            f"Page (1–{total_pages})",
            min_value=1,
            max_value=total_pages,
            value=1,
            step=1,
            key=f"{key_prefix}_page_num",
        )
    )
    start_idx = (page_num - 1) * page_size
    end_idx = min(start_idx + page_size, total)
    c3.caption(f"Showing **{start_idx + 1}–{end_idx}** of **{total}** itineraries")
    return items[start_idx:end_idx], start_idx


def render_itinerary_card(
    itin: NormalizedItinerary,
    *,
    index: int,
    selected_for_compare: bool,
    on_toggle_compare: Callable[[str, bool], None],
    on_select_next_leg: Callable[[NormalizedItinerary], None] | None = None,
    next_leg_button_label: str = "Select Outbound & Load Return Flights",
    on_lookup_booking: Callable[[NormalizedItinerary], None] | None = None,
    booking_options: tuple[BookingOption, ...] | None = None,
    key_scope: str = "live",
) -> None:
    """Render a full multi-segment itinerary card with layovers and action controls."""
    group_badge = "Top / Best Flight" if itin.result_group == "best_flights" else "Other Flight"
    stops_label = "Nonstop" if itin.is_direct else f"{itin.stops_count} stop{'s' if itin.stops_count > 1 else ''}"
    airlines_text = ", ".join(itin.airlines) if itin.airlines else "Unknown Airline"

    with st.container(border=True):
        top_cols = st.columns([4, 2, 2, 2])
        with top_cols[0]:
            st.markdown(f"**#{index} · {airlines_text}**")
            st.caption(
                f"{group_badge} · {itin.departure_airport} ({itin.departure_time_text or 'N/A'}) "
                f"→ {itin.arrival_airport} ({itin.arrival_time_text or 'N/A'})"
            )
        with top_cols[1]:
            st.markdown(f"**Fare:** {format_money(itin.total_price, itin.currency)}")
        with top_cols[2]:
            st.markdown(f"**Duration:** {format_duration(itin.total_duration_minutes)} · {stops_label}")
        with top_cols[3]:
            st.markdown(f"**Carbon:** {format_carbon(itin.carbon_emissions)}")

        action_cols = st.columns([2, 2, 2])
        with action_cols[0]:
            checked = st.checkbox(
                "Compare itinerary",
                value=selected_for_compare,
                key=f"cmp_{key_scope}_{index}_{itin.itinerary_key}",
            )
            if checked != selected_for_compare:
                on_toggle_compare(itin.itinerary_key, checked)

        with action_cols[1]:
            if on_select_next_leg is not None and itin.departure_token:
                if st.button(
                    next_leg_button_label,
                    key=f"dep_{key_scope}_{index}_{itin.itinerary_key}",
                    width="stretch",
                ):
                    on_select_next_leg(itin)

        with action_cols[2]:
            if on_lookup_booking is not None and itin.booking_token:
                if st.button(
                    "Fetch Booking Options",
                    key=f"book_{key_scope}_{index}_{itin.itinerary_key}",
                    width="stretch",
                ):
                    on_lookup_booking(itin)
            elif on_lookup_booking is not None and not itin.departure_token:
                st.caption("Booking token not returned for this itinerary")

        with st.expander(f"View {len(itin.segments)} Flight Segment(s) & Layover Details"):
            layover_after = {lay.after_segment_order: lay for lay in itin.layovers}
            for seg in itin.segments:
                dep_term = f" (Terminal {seg.departure_terminal})" if seg.departure_terminal else ""
                arr_term = f" (Terminal {seg.arrival_terminal})" if seg.arrival_terminal else ""
                flight_tag = f" · Flight {seg.flight_number}" if seg.flight_number else ""
                st.markdown(
                    f"**Segment {seg.segment_order}: {seg.airline}{flight_tag}** — "
                    f"{seg.departure_airport_code}{dep_term} ({seg.departure_time_text or 'N/A'}) → "
                    f"{seg.arrival_airport_code}{arr_term} ({seg.arrival_time_text or 'N/A'}) "
                    f"· Duration: `{format_duration(seg.duration_minutes)}`"
                )
                extras: list[str] = []
                if seg.airplane:
                    extras.append(f"Aircraft: {seg.airplane}")
                if seg.legroom:
                    extras.append(f"Legroom: {seg.legroom}")
                if seg.travel_class:
                    extras.append(f"Cabin: {seg.travel_class}")
                if seg.overnight:
                    extras.append("Overnight flight")
                if seg.often_delayed_by_over_30_min:
                    extras.append("Often delayed 30+ min")
                if extras:
                    st.caption(" | ".join(extras))

                if seg.segment_order in layover_after:
                    lay = layover_after[seg.segment_order]
                    overnight_note = " (Overnight layover)" if lay.overnight else ""
                    st.info(
                        f"Layover at **{lay.airport_code}**"
                        f"{f' ({lay.airport_name})' if lay.airport_name else ''}: "
                        f"**{format_duration(lay.duration_minutes)}**{overnight_note}"
                    )

        if booking_options is not None:
            render_booking_options_panel(booking_options)
