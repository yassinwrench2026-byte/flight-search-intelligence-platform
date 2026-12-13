"""Curated static airport directory for offline autocomplete and metadata fallback."""

from __future__ import annotations

from schemas import AirportMetadata

# Curated reference directory (Indian hubs + major global gateways).
# Live SerpAPI responses also supply an `airports` block that enriches MySQL.
CURATED_AIRPORTS: tuple[AirportMetadata, ...] = (
    AirportMetadata("MAA", "Chennai International Airport", "Chennai", "IN"),
    AirportMetadata("DEL", "Indira Gandhi International Airport", "New Delhi", "IN"),
    AirportMetadata("BOM", "Chhatrapati Shivaji Maharaj International Airport", "Mumbai", "IN"),
    AirportMetadata("BLR", "Kempegowda International Airport", "Bengaluru", "IN"),
    AirportMetadata("HYD", "Rajiv Gandhi International Airport", "Hyderabad", "IN"),
    AirportMetadata("CCU", "Netaji Subhas Chandra Bose International Airport", "Kolkata", "IN"),
    AirportMetadata("COK", "Cochin International Airport", "Kochi", "IN"),
    AirportMetadata("AMD", "Sardar Vallabhbhai Patel International Airport", "Ahmedabad", "IN"),
    AirportMetadata("PNQ", "Pune Airport", "Pune", "IN"),
    AirportMetadata("GOI", "Dabolim Airport", "Goa", "IN"),
    AirportMetadata("GOX", "Manohar International Airport", "North Goa", "IN"),
    AirportMetadata("TRV", "Thiruvananthapuram International Airport", "Thiruvananthapuram", "IN"),
    AirportMetadata("CJB", "Coimbatore International Airport", "Coimbatore", "IN"),
    AirportMetadata("IXM", "Madurai Airport", "Madurai", "IN"),
    AirportMetadata("TRZ", "Tiruchirappalli International Airport", "Tiruchirappalli", "IN"),
    AirportMetadata("JAI", "Jaipur International Airport", "Jaipur", "IN"),
    AirportMetadata("LKO", "Chaudhary Charan Singh International Airport", "Lucknow", "IN"),
    AirportMetadata("ATQ", "Sri Guru Ram Dass Jee International Airport", "Amritsar", "IN"),
    AirportMetadata("DXB", "Dubai International Airport", "Dubai", "AE"),
    AirportMetadata("AUH", "Zayed International Airport", "Abu Dhabi", "AE"),
    AirportMetadata("DOH", "Hamad International Airport", "Doha", "QA"),
    AirportMetadata("SIN", "Singapore Changi Airport", "Singapore", "SG"),
    AirportMetadata("KUL", "Kuala Lumpur International Airport", "Kuala Lumpur", "MY"),
    AirportMetadata("BKK", "Suvarnabhumi Airport", "Bangkok", "TH"),
    AirportMetadata("LHR", "Heathrow Airport", "London", "GB"),
    AirportMetadata("LGW", "Gatwick Airport", "London", "GB"),
    AirportMetadata("FRA", "Frankfurt Airport", "Frankfurt", "DE"),
    AirportMetadata("CDG", "Charles de Gaulle Airport", "Paris", "FR"),
    AirportMetadata("AMS", "Amsterdam Airport Schiphol", "Amsterdam", "NL"),
    AirportMetadata("JFK", "John F. Kennedy International Airport", "New York", "US"),
    AirportMetadata("EWR", "Newark Liberty International Airport", "Newark", "US"),
    AirportMetadata("SFO", "San Francisco International Airport", "San Francisco", "US"),
    AirportMetadata("ORD", "O'Hare International Airport", "Chicago", "US"),
    AirportMetadata("LAX", "Los Angeles International Airport", "Los Angeles", "US"),
    AirportMetadata("YYZ", "Toronto Pearson International Airport", "Toronto", "CA"),
    AirportMetadata("SYD", "Sydney Kingsford Smith Airport", "Sydney", "AU"),
    AirportMetadata("MEL", "Melbourne Airport", "Melbourne", "AU"),
    AirportMetadata("HND", "Haneda Airport", "Tokyo", "JP"),
    AirportMetadata("NRT", "Narita International Airport", "Tokyo", "JP"),
    AirportMetadata("YUL", "Montréal–Pierre Elliott Trudeau International Airport", "Montreal", "CA")
)

AIRPORT_BY_IATA: dict[str, AirportMetadata] = {a.iata_code: a for a in CURATED_AIRPORTS}


def search_airports(query: str, limit: int = 12) -> list[AirportMetadata]:
    """Filter curated airports by IATA code, city, or airport name."""
    cleaned = (query or "").strip().lower()
    if not cleaned:
        return list(CURATED_AIRPORTS[:limit])

    exact_iata: list[AirportMetadata] = []
    prefix_matches: list[AirportMetadata] = []
    substring_matches: list[AirportMetadata] = []

    for airport in CURATED_AIRPORTS:
        code = airport.iata_code.lower()
        city = (airport.city or "").lower()
        name = (airport.airport_name or "").lower()
        if code == cleaned:
            exact_iata.append(airport)
        elif code.startswith(cleaned) or city.startswith(cleaned):
            prefix_matches.append(airport)
        elif cleaned in code or cleaned in city or cleaned in name:
            substring_matches.append(airport)

    return (exact_iata + prefix_matches + substring_matches)[:limit]


def format_airport_label(airport: AirportMetadata) -> str:
    """Human-readable selector label for Streamlit autocomplete dropdowns."""
    city_part = f"{airport.city} - " if airport.city else ""
    name_part = airport.airport_name or airport.iata_code
    country_part = f" ({airport.country_code})" if airport.country_code else ""
    return f"{airport.iata_code} | {city_part}{name_part}{country_part}"
