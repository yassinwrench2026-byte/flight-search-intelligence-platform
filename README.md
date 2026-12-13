# Flight Search Intelligence Platform

Production-oriented Python, Streamlit, SerpAPI (`google_flights`), and MySQL 8.0 application enhanced from the baseline `flight_search_app.py` and `sql flight code.txt` starter deliverables.

## Key Capabilities

- **Layered Architecture**: Clean separation across UI (`app.py`, `ui_components.py`), validation (`validators.py`), typed schemas (`schemas.py`), API client (`serpapi_client.py`), caching (`cache.py`), business services (`flight_service.py`, `analytics_service.py`, `auth_service.py`), persistence (`models.py`, `repository.py`), configuration (`config.py`), and structured redacting logs (`logging_config.py`).
- **SerpAPI Google Flights Integration**:
  - Default currency **`INR`** (Indian Rupees) with configurable ISO currencies and `hl`/`gl` locale settings (`en`/`in` defaults).
  - Supports **One-way** (`type=2`), **Round-trip** (`type=1` with `departure_token` outbound -> return selection), and **Multi-city** (`type=3` with `multi_city_json` sequential leg selection).
  - Full passenger composition (`adults`, `children`, `infants_in_seat`, `infants_on_lap`), cabin classes, and advanced filters (`stops`, `sort_by`, `max_price`, mutually exclusive `include_airlines`/`exclude_airlines`, `bags`, `outbound_times`, `return_times`, `layover_duration`, `exclude_conns`, `max_duration`, `emissions`, `deep_search`).
  - Handles both `best_flights` and `other_flights`, multi-segment legs, layovers, `carbon_emissions`, `price_insights`, and `airports` metadata without fabricating missing values.
  - User-triggered **`booking_token`** lookup with explicit non-purchase disclosure.
- **MySQL 8.0 Persistence & Security**:
  - Normalized parent/child schema (`airports`, `searches`, `itineraries`, `flight_segments`, `layovers`, `booking_options`, `api_audit`, `app_users`, `saved_routes`, `price_watches`) with `DECIMAL(12,2)` money + ISO `currency`, UTC timestamps, foreign keys, indexes, and transactional rollback.
  - Least-privilege DB account script ([sql/02_least_privilege_user.sql](sql/02_least_privilege_user.sql)) and backward-compatible migration from `flight_app5` ([sql/03_migrate_from_flight_app5.sql](sql/03_migrate_from_flight_app5.sql)).
  - Secrets loaded via `.env` or `.streamlit/secrets.toml` with automatic secret redaction in JSON logs.

## Project Structure

```text
Application/
├── app.py                          # Streamlit UI entrypoint
├── ui_components.py                # Modular UI rendering helpers
├── config.py                       # .env / env / st.secrets loader & validation
├── logging_config.py               # Structured JSON logs + correlation IDs + redaction
├── schemas.py                      # Typed DTOs & SerpAPI enums
├── validators.py                   # Strict domain & API input validation
├── airport_data.py                 # Curated static airport directory for autocomplete
├── serpapi_client.py               # SerpAPI HTTP client, retries & normalization
├── cache.py                        # Thread-safe TTL cache
├── flight_service.py               # Search orchestration, filtering, sorting & comparison
├── analytics_service.py            # Observed fare trend summaries
├── auth_service.py                 # Optional scrypt user authentication
├── models.py                       # SQLAlchemy 2.x ORM models
├── repository.py                   # Transactional DB reads/writes & retention cleanup
├── sql/
│   ├── 01_schema.sql               # Clean MySQL 8.0 schema
│   ├── 02_least_privilege_user.sql # Dedicated non-root DB user setup
│   ├── 03_migrate_from_flight_app5.sql
│   └── 04_retention_cleanup.sql
├── tests/
│   ├── fixtures/                   # Recorded mock SerpAPI JSON payloads
│   ├── conftest.py
│   ├── test_validators.py
│   ├── test_serpapi_client.py
│   ├── test_repository_and_service.py
│   └── test_config_logging_auth.py
├── docs/
│   ├── ER_DIAGRAM.md
│   ├── TECHNICAL_REPORT.md
│   └── STEP_BY_STEP_GUIDE.md
├── .env.example
├── .streamlit/
│   ├── config.toml
│   └── secrets.toml.example
├── Dockerfile
├── docker-compose.yml
├── pyproject.toml
└── requirements.txt
```

## Setup & Installation

### 1. Security Pre-Check (Mandatory)
Before running against live services:
- **Revoke/rotate** the SerpAPI key and MySQL `root` password that were previously exposed in the legacy starter files.
- Never paste real credentials into source files, screenshots, logs, or Git commits.

### 2. Python Environment
```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

### 3. Configure Secrets
Copy `.env.example` to `.env` (or `.streamlit/secrets.toml.example` to `.streamlit/secrets.toml`) and fill in your rotated credentials:
```powershell
Copy-Item .env.example .env
```

### 4. MySQL 8.0 Database Setup
Run as a MySQL admin user:
1. Create schema: execute `sql/01_schema.sql`.
2. Edit the password placeholder in `sql/02_least_privilege_user.sql` locally (do not commit the real password) and execute it to create `flight_app_user` and drop the legacy `flight_app` user.
3. *(Optional, if upgrading from legacy `flight_app5`)* Execute `sql/03_migrate_from_flight_app5.sql`.

### 5. Run the Streamlit Application
```powershell
py -m streamlit run app.py
```

### 6. Run Automated Tests (No Live API Quota Used)
```powershell
py -m pytest
```

### 7. Optional Docker Run
```bash
docker compose up --build
```
Set `SERPAPI_API_KEY` and `DB_PASSWORD` in your local `.env` before running `docker compose`.

## Troubleshooting
- **Missing or invalid `SERPAPI_API_KEY`**: The sidebar displays `SerpAPI Key: Missing / Placeholder` and API calls raise an actionable auth message without leaking keys.
- **Database unavailable**: The app still starts in stateless mode and shows a clear sidebar status; verify `MySQL80` service is running and `DB_*` values in `.env` match `sql/02_least_privilege_user.sql`.
- **Deep Search timeouts**: Increase `SERPAPI_DEEP_SEARCH_TIMEOUT_SECONDS` in `.env` or disable `Deep Search` for faster responses.
