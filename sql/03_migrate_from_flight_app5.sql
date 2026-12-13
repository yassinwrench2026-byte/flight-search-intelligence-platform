-- ==============================================================================
-- Backward-Compatible Migration Script: legacy `flight_app5` -> `flight_intelligence`
--
-- Backward-compatibility decisions:
-- 1. Legacy `flight_app5` tables (airports, searches, flights) are left intact
--    during migration so rollback remains non-destructive.
-- 2. Legacy `flights` rows stored only a single flattened leg and assumed USD
--    with no currency column. Each legacy row is migrated into:
--      - One parent `itineraries` row (result_group='legacy_migrated', currency='USD')
--      - One ordered child `flight_segments` row (segment_order=1)
-- 3. Legacy `searches` rows lacked trip_type, passenger counts, cabin, and status.
--    They are backfilled with one-way defaults (trip_type=2, adults=1, cabin_class=1,
--    currency='USD', status='LEGACY_MIGRATED') and deterministic correlation IDs.
-- 4. Run `sql/01_schema.sql` first to create `flight_intelligence`.
-- ==============================================================================

USE flight_intelligence;

-- 1. Migrate airports
INSERT IGNORE INTO flight_intelligence.airports (iata_code)
SELECT UPPER(TRIM(iata_code))
FROM flight_app5.airports
WHERE iata_code IS NOT NULL AND TRIM(iata_code) <> '';

-- 2. Migrate searches (preserving original search_id when target table is empty)
INSERT IGNORE INTO flight_intelligence.searches (
    search_id,
    correlation_id,
    source_airport_id,
    destination_airport_id,
    outbound_date,
    trip_type,
    adults,
    children,
    infants_in_seat,
    infants_on_lap,
    cabin_class,
    currency,
    hl,
    gl,
    status,
    result_count,
    searched_at
)
SELECT
    s.search_id,
    CONCAT('legacy-', s.search_id),
    a_src_new.airport_id,
    a_dst_new.airport_id,
    COALESCE(s.travel_date, DATE(s.search_timestamp)),
    2,
    1,
    0,
    0,
    0,
    1,
    'USD',
    'en',
    'us',
    'LEGACY_MIGRATED',
    (SELECT COUNT(*) FROM flight_app5.flights f WHERE f.search_id = s.search_id),
    COALESCE(s.search_timestamp, CURRENT_TIMESTAMP)
FROM flight_app5.searches s
JOIN flight_app5.airports a_src_old ON s.source_airport_id = a_src_old.airport_id
JOIN flight_app5.airports a_dst_old ON s.destination_airport_id = a_dst_old.airport_id
JOIN flight_intelligence.airports a_src_new ON UPPER(TRIM(a_src_old.iata_code)) = a_src_new.iata_code
JOIN flight_intelligence.airports a_dst_new ON UPPER(TRIM(a_dst_old.iata_code)) = a_dst_new.iata_code;

-- 3. Migrate legacy flat `flights` into parent `itineraries`
INSERT IGNORE INTO flight_intelligence.itineraries (
    search_id,
    itinerary_key,
    result_group,
    total_price,
    currency,
    total_duration_minutes,
    stops_count,
    airlines_summary,
    created_at
)
SELECT
    f.search_id,
    CONCAT('legacy-flight-', f.flight_id),
    'legacy_migrated',
    f.price,
    'USD',
    f.duration_minutes,
    0,
    f.airline,
    COALESCE(s.search_timestamp, CURRENT_TIMESTAMP)
FROM flight_app5.flights f
JOIN flight_app5.searches s ON f.search_id = s.search_id
JOIN flight_intelligence.searches s_new ON s_new.search_id = f.search_id;

-- 4. Create one ordered segment per migrated legacy itinerary
INSERT IGNORE INTO flight_intelligence.flight_segments (
    itinerary_id,
    segment_order,
    airline,
    departure_airport,
    departure_time_text,
    departure_datetime,
    arrival_airport,
    arrival_time_text,
    arrival_datetime,
    duration_minutes
)
SELECT
    i.itinerary_id,
    1,
    COALESCE(f.airline, 'Unknown'),
    COALESCE(f.departure_airport, 'UNK'),
    DATE_FORMAT(f.departure_time, '%Y-%m-%d %H:%i'),
    f.departure_time,
    COALESCE(f.arrival_airport, 'UNK'),
    DATE_FORMAT(f.arrival_time, '%Y-%m-%d %H:%i'),
    f.arrival_time,
    f.duration_minutes
FROM flight_app5.flights f
JOIN flight_intelligence.itineraries i
  ON i.search_id = f.search_id
 AND i.itinerary_key = CONCAT('legacy-flight-', f.flight_id);
