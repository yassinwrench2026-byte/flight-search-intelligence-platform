# Entity-Relationship Diagram & Schema Reference

## Mermaid ER Diagram

```mermaid
erDiagram
    AIRPORTS {
        int airport_id PK
        varchar iata_code UK
        varchar airport_name
        varchar city
        char country_code
        datetime created_at
    }

    APP_USERS {
        int user_id PK
        varchar username UK
        varchar email UK
        varchar password_hash
        varchar role
        boolean is_active
        datetime created_at
    }

    SEARCHES {
        int search_id PK
        varchar correlation_id
        int user_id FK
        int source_airport_id FK
        int destination_airport_id FK
        date outbound_date
        date return_date
        json multi_city_json
        tinyint trip_type
        tinyint adults
        tinyint children
        tinyint infants_in_seat
        tinyint infants_on_lap
        tinyint cabin_class
        char currency
        varchar hl
        varchar gl
        json filter_json
        json price_insights_json
        varchar status
        int result_count
        datetime searched_at
    }

    ITINERARIES {
        int itinerary_id PK
        int search_id FK
        varchar itinerary_key
        varchar result_group
        decimal total_price
        char currency
        int total_duration_minutes
        tinyint stops_count
        varchar airlines_summary
        int carbon_this_flight_grams
        int carbon_typical_grams
        int carbon_diff_percent
        text departure_token
        text booking_token
        boolean is_favourite
        datetime created_at
    }

    FLIGHT_SEGMENTS {
        int segment_id PK
        int itinerary_id FK
        smallint segment_order
        varchar airline
        varchar flight_number
        varchar departure_airport
        varchar departure_airport_name
        varchar departure_time_text
        datetime departure_datetime
        varchar departure_terminal
        varchar arrival_airport
        varchar arrival_airport_name
        varchar arrival_time_text
        datetime arrival_datetime
        varchar arrival_terminal
        int duration_minutes
        varchar airplane
        varchar legroom
        varchar travel_class
        boolean often_delayed
        boolean overnight
    }

    LAYOVERS {
        int layover_id PK
        int itinerary_id FK
        smallint after_segment_order
        varchar airport_code
        varchar airport_name
        int duration_minutes
        boolean overnight
    }

    BOOKING_OPTIONS {
        int booking_option_id PK
        int itinerary_id FK
        varchar provider_name
        decimal price
        char currency
        text booking_url
        varchar option_title
        json fare_details_json
        datetime retrieved_at
    }

    API_AUDIT {
        int audit_id PK
        varchar correlation_id
        int search_id FK
        varchar endpoint_action
        varchar outcome
        varchar status_category
        int http_status
        int latency_ms
        boolean cache_hit
        varchar error_summary
        datetime created_at
    }

    SAVED_ROUTES {
        int saved_route_id PK
        int user_id FK
        varchar origin_iata
        varchar destination_iata
        tinyint trip_type
        tinyint cabin_class
        char currency
        varchar label
        boolean is_favourite
        datetime created_at
    }

    PRICE_WATCHES {
        int watch_id PK
        int user_id FK
        varchar origin_iata
        varchar destination_iata
        date outbound_date
        date return_date
        tinyint trip_type
        tinyint cabin_class
        char currency
        decimal target_price
        decimal last_observed_price
        datetime last_checked_at
        boolean is_active
        varchar notify_email
        datetime created_at
    }

    AIRPORTS ||--o{ SEARCHES : "source / destination"
    APP_USERS ||--o{ SEARCHES : "initiates"
    APP_USERS ||--o{ SAVED_ROUTES : "saves"
    APP_USERS ||--o{ PRICE_WATCHES : "subscribes"
    SEARCHES ||--o{ ITINERARIES : "contains"
    SEARCHES ||--o{ API_AUDIT : "logged_by"
    ITINERARIES ||--o{ FLIGHT_SEGMENTS : "ordered_legs"
    ITINERARIES ||--o{ LAYOVERS : "connections"
    ITINERARIES ||--o{ BOOKING_OPTIONS : "provider_offers"
```

## Backward-Compatibility Decisions (`flight_app5` -> `flight_intelligence`)

1. **Non-Destructive Migration**: Legacy `flight_app5` tables (`airports`, `searches`, `flights`) remain untouched while [03_migrate_from_flight_app5.sql](../sql/03_migrate_from_flight_app5.sql) copies and normalizes historical records into `flight_intelligence`.
2. **Legacy Flattened Flight Mapping**: Because `flight_app5.flights` collapsed multi-leg itineraries into a single departure/arrival pair without a currency column, each legacy row maps to one parent `itineraries` row (`result_group = 'legacy_migrated'`, `currency = 'USD'`) and one ordered `flight_segments` row (`segment_order = 1`).
3. **Referential Integrity & Cascading Deletes**: `searches -> itineraries -> flight_segments / layovers / booking_options` enforce `ON DELETE CASCADE`, ensuring retention cleanup never leaves orphaned child records. `searches -> airports` uses `ON DELETE RESTRICT`.
4. **Precision Money & Time Handling**: All monetary columns use `DECIMAL(12,2)` paired with explicit `CHAR(3)` ISO currency codes (`INR` default in the new platform). Audit and search timestamps are stored consistently in UTC (`searched_at`, `created_at`, `retrieved_at`), while segment local departure/arrival strings (`departure_time_text`, `arrival_time_text`) preserve airport-local context for UI display.
