# Technical Report — Flight Search Intelligence Platform

## 1. Executive Summary & Baseline Audit
The supplied starter files (`flight_search_app.py` and `sql flight code.txt`) implemented a minimal one-way (`type=2`, `currency=USD`) Streamlit prototype with direct SQL cursor calls and embedded credentials. A full deep scan identified seven critical gaps:

1. **Exposed Secrets & Excessive DB Privilege**: Literal `API_KEY` and `mysql+pymysql://root:root@...` connection string in source code; `sql flight code.txt` granted privileges to `flight_app` on a misspelled `flight_apps.*` database.
2. **Unchecked HTTP & JSON Parsing**: `requests.get()` omitted `raise_for_status()` and dumped up to 3,000 characters of raw API JSON into the UI on empty results.
3. **Premature & Lossy Persistence**: `save_search()` persisted searches before checking whether usable flights existed; `save_flight()` flattened multi-segment itineraries to `segments[0]` and `segments[-1]`, dropped layovers, flight numbers, terminals, emissions, and tokens, cast prices to `float` without currency, and swallowed DB errors with `print()`.
4. **Missing Input Validation**: No validation for IATA format, `origin != destination`, future dates, round-trip date ordering, passenger counts, or mutually exclusive filters.
5. **Limited SerpAPI Support**: Only `type=2` one-way queries; `other_flights` ignored whenever `best_flights` was non-empty; results sliced at `[:5]`.
6. **Rerun & Cost Risks**: No caching layer or deduplication against Streamlit script reruns.
7. **Minimal UX**: Plain-text `st.text_area` output without sorting, filtering, comparison, booking-option discovery, or search history.

## 2. Layered Architecture

| Module | Responsibility |
| :--- | :--- |
| `app.py`, `ui_components.py` | Streamlit layout, widgets, session state, and visual components only |
| `config.py` | `.env`, OS env, and `st.secrets` loading with startup validation |
| `logging_config.py` | JSON structured logging, correlation IDs, and secret redaction |
| `schemas.py` | Immutable typed dataclasses, SerpAPI enums (`TripType`, `CabinClass`, `StopsFilter`, `SortOption`) |
| `validators.py` | Strict pre-API validation (IATA, dates, passengers, INR/ISO currencies, filters, tokens) |
| `airport_data.py` | Curated static airport directory for autocomplete |
| `serpapi_client.py` | Dedicated `google_flights` HTTP client, retries, error taxonomy, and response normalization |
| `cache.py` | Thread-safe bounded in-memory TTL cache |
| `flight_service.py` | Search orchestration, caching, client-side sorting/filtering, comparison, and rate-limited price watch |
| `analytics_service.py` | Observed historical fare summaries (explicitly non-predictive) |
| `auth_service.py` | Optional `scrypt` password hashing and user authentication |
| `models.py`, `repository.py` | SQLAlchemy 2.x ORM, transactional unit-of-work, idempotent writes, retention purge |

## 3. SerpAPI Integration, Usage & Cost Control

### Supported Parameters (`engine=google_flights`)
- **Core**: `departure_id`, `arrival_id`, `outbound_date`, `return_date` (`type=1`), `multi_city_json` (`type=3`), `type` (`1`/`2`/`3`), `adults`, `children`, `infants_in_seat`, `infants_on_lap`, `travel_class` (`1`–`4`), `currency` (**`INR` default**), `hl` (`en` default), `gl` (`in` default).
- **Filters**: `stops`, `sort_by`, `max_price`, mutually exclusive `include_airlines` / `exclude_airlines`, `bags`, `outbound_times`, `return_times` (round-trip only), `layover_duration`, `exclude_conns`, `max_duration`, `emissions=1`, `deep_search=true`.
- **Follow-up Tokens**: `departure_token` (round-trip return leg / multi-city next leg) and `booking_token` (provider booking options lookup; never sent alongside `departure_token`).

### API Calls per User Action & Cost Controls
- **One-way search**: 1 API call (0 calls on cache hit within `CACHE_TTL_SECONDS`).
- **Round-trip outbound + return selection**: 1 call for outbound + 1 call when user selects an outbound itinerary (`departure_token`).
- **Multi-city sequential selection**: 1 initial call + 1 call per subsequent leg selection via `departure_token`.
- **Booking-option lookup**: 1 call per itinerary ONLY when explicitly clicked by the user (cached for up to 300s).
- **Deep Search**: Increases latency (up to 45s timeout) and performs deeper scraping; disabled by default with an explicit UI warning.
- **Freshness**: Every live and cached result displays its UTC retrieval timestamp and a notice that fares are not guaranteed bookable.

## 4. Database Changes & Persistence Rules
- **SUCCESS**: Atomically persists `airports` metadata, `searches` header, all `itineraries` (`best_flights` and `other_flights`), ordered `flight_segments`, `layovers`, and optional `price_insights_json` in a single transaction.
- **EMPTY**: Persists `searches` with `status='EMPTY'` and `result_count=0`, without orphan itineraries.
- **ERROR**: Rolls back any failed DB write and records a sanitized `api_audit` event (no raw secrets).
- **Retention**: Configurable retention policy (`90` days for searches, `30` days for audit logs) enforced via `repository.purge_expired_records()` and `sql/04_retention_cleanup.sql`.

## 5. Security & Privacy Controls
- Compromised starter secrets removed and documented for mandatory rotation.
- Dedicated least-privilege MySQL user (`flight_app_user`) with `SELECT, INSERT, UPDATE, DELETE` on `flight_intelligence.*` only.
- Parameterized SQLAlchemy queries throughout (`text("SELECT 1")` only for health check).
- Password hashing via `hashlib.scrypt` with 16-byte random salt and `hmac.compare_digest`.
- Zero payment-card or government-ID fields collected or persisted.
- External booking links are clearly labeled as off-platform third-party redirects.

## 6. Limitations & Future Work
- **Cache Scope**: In-memory TTL cache is per-process; multi-worker deployments should swap `cache.py` for Redis.
- **Airport Autocomplete**: Uses a curated static list plus live SerpAPI `airports` enrichment; can be expanded with an OpenFlights/IATA dataset import job.
- **Price Watch Notifications**: Currently updates observed prices on user-triggered rate-limited checks; background scheduled notifications can be attached using an external worker queue with SMTP/webhook credentials.
