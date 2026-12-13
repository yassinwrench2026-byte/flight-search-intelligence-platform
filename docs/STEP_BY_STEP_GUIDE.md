# Step-by-Step Development & Deployment Guide

Follow these exact steps to understand, configure, validate, and run the Flight Search Intelligence Platform end to end.

## Step 1 — Audit & Rotate Compromised Starter Credentials
1. Revoke the SerpAPI key that appeared in the legacy `flight_search_app.py`.
2. Change the MySQL `root` password if it was used locally, and remove the misconfigured legacy `flight_app` user.
3. Keep all secrets exclusively in `.env` or `.streamlit/secrets.toml` (both excluded by `.gitignore`).

## Step 2 — Provision MySQL 8.0 Schema & Least-Privilege User
1. Ensure the `MySQL80` service is running.
2. Execute `sql/01_schema.sql` as a MySQL administrator to create `flight_intelligence` and all normalized tables (`airports`, `app_users`, `searches`, `itineraries`, `flight_segments`, `layovers`, `booking_options`, `api_audit`, `saved_routes`, `price_watches`).
3. Update the placeholder password inside `sql/02_least_privilege_user.sql` and run it to create `'flight_app_user'@'localhost'` with `SELECT, INSERT, UPDATE, DELETE` privileges on `flight_intelligence.*`.
4. If migrating legacy records from `flight_app5`, execute `sql/03_migrate_from_flight_app5.sql`.

## Step 3 — Set Up Python Environment & Secrets
1. Create and activate a virtual environment:
   ```powershell
   py -m venv .venv
   .\.venv\Scripts\Activate.ps1
   python -m pip install -r requirements.txt
   ```
2. Copy `.env.example` to `.env` and populate `SERPAPI_API_KEY`, `DB_USER=flight_app_user`, `DB_PASSWORD`, and `DEFAULT_CURRENCY=INR`.

## Step 4 — Review Modular Code Flow
1. **Validation (`validators.py` + `schemas.py`)**: Every user input is converted into immutable `FlightSearchCriteria` and validated before touching SerpAPI (IATA format, `origin != destination`, non-past dates, return >= outbound, passenger limits, mutually exclusive airline filters, and `INR` default currency).
2. **API Client (`serpapi_client.py`)**: Builds whitelisted `google_flights` parameters, applies bounded exponential-backoff retries only on transient errors (`Timeout`, `ConnectionError`, HTTP `429`/`5xx`), enforces `raise_for_status()`, checks API `error` payloads, and normalizes all segments, layovers, emissions, `price_insights`, and tokens.
3. **Service & Cache (`flight_service.py` + `cache.py`)**: Deduplicates repeat queries across Streamlit reruns using `TTLCache`, enforces persistence rules, supports sorting/filtering/comparison of 3+ itineraries, and rate-limits price-watch checks.
4. **Persistence (`models.py` + `repository.py`)**: Persists searches, itineraries, segments, layovers, booking options, and `api_audit` rows inside transactional `session_scope()` blocks with rollback on failure.
5. **UI (`app.py` + `ui_components.py`)**: Presents 6 dedicated tabs (Search & Results, Compare Itineraries, Search History, Fare & Carbon Analytics, Saved Routes & Price Watch, Operations & Health) with freshness banners and non-purchase disclosures.

## Step 5 — Verify Automated Tests (Offline Mocked Suite)
Run the test suite to validate all validators, SerpAPI error paths, response normalization, transactional DB persistence, caching, sorting, comparison, secret redaction, and auth:
```powershell
py -m pytest
```

## Step 6 — Launch & Smoke Test
Start Streamlit:
```powershell
py -m streamlit run app.py
```
Verify in the browser:
1. Sidebar shows `SerpAPI Key: Configured` and `MySQL Persistence: Connected`.
2. Run a one-way `INR` search (e.g., `MAA -> DEL`) and expand segments/layovers.
3. Check **Compare itinerary** on 3+ results and inspect the **Compare Itineraries** tab.
4. Click **Fetch Booking Options** on a result with a `booking_token` and verify the non-purchase disclaimer.
5. Inspect **Search History**, **Fare & Carbon Analytics**, **Saved Routes & Price Watch**, and **Operations & Health**.
