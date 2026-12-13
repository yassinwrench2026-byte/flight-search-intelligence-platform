-- ==============================================================================
-- Flight Search Intelligence Platform - Clean Replacement MySQL 8.0 Schema
-- ==============================================================================

CREATE DATABASE IF NOT EXISTS flight_intelligence
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE flight_intelligence;

CREATE TABLE IF NOT EXISTS airports (
    airport_id INT AUTO_INCREMENT PRIMARY KEY,
    iata_code VARCHAR(10) NOT NULL,
    airport_name VARCHAR(150) NULL,
    city VARCHAR(100) NULL,
    country_code CHAR(2) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_airports_iata UNIQUE (iata_code)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_users (
    user_id INT AUTO_INCREMENT PRIMARY KEY,
    username VARCHAR(64) NOT NULL,
    email VARCHAR(160) NOT NULL,
    password_hash VARCHAR(255) NOT NULL,
    role VARCHAR(20) NOT NULL DEFAULT 'USER',
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT uq_app_users_username UNIQUE (username),
    CONSTRAINT uq_app_users_email UNIQUE (email)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS searches (
    search_id INT AUTO_INCREMENT PRIMARY KEY,
    correlation_id VARCHAR(64) NOT NULL,
    user_id INT NULL,
    source_airport_id INT NOT NULL,
    destination_airport_id INT NOT NULL,
    outbound_date DATE NOT NULL,
    return_date DATE NULL,
    multi_city_json JSON NULL,
    trip_type TINYINT NOT NULL,
    adults TINYINT NOT NULL DEFAULT 1,
    children TINYINT NOT NULL DEFAULT 0,
    infants_in_seat TINYINT NOT NULL DEFAULT 0,
    infants_on_lap TINYINT NOT NULL DEFAULT 0,
    cabin_class TINYINT NOT NULL DEFAULT 1,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    hl VARCHAR(10) NOT NULL DEFAULT 'en',
    gl CHAR(2) NOT NULL DEFAULT 'in',
    filter_json JSON NULL,
    price_insights_json JSON NULL,
    status VARCHAR(20) NOT NULL,
    result_count INT NOT NULL DEFAULT 0,
    searched_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_searches_user
        FOREIGN KEY (user_id) REFERENCES app_users(user_id) ON DELETE SET NULL,
    CONSTRAINT fk_searches_source_airport
        FOREIGN KEY (source_airport_id) REFERENCES airports(airport_id) ON DELETE RESTRICT,
    CONSTRAINT fk_searches_dest_airport
        FOREIGN KEY (destination_airport_id) REFERENCES airports(airport_id) ON DELETE RESTRICT,
    CONSTRAINT chk_searches_passengers CHECK (adults >= 1 AND (adults + children + infants_in_seat + infants_on_lap) <= 9),
    INDEX idx_searches_route_date (source_airport_id, destination_airport_id, outbound_date),
    INDEX idx_searches_searched_at (searched_at),
    INDEX idx_searches_correlation (correlation_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS itineraries (
    itinerary_id INT AUTO_INCREMENT PRIMARY KEY,
    search_id INT NOT NULL,
    itinerary_key VARCHAR(64) NOT NULL,
    result_group VARCHAR(20) NOT NULL,
    total_price DECIMAL(12, 2) NULL,
    currency CHAR(3) NOT NULL,
    total_duration_minutes INT NULL,
    stops_count TINYINT NOT NULL DEFAULT 0,
    airlines_summary VARCHAR(255) NULL,
    carbon_this_flight_grams INT NULL,
    carbon_typical_grams INT NULL,
    carbon_diff_percent INT NULL,
    departure_token TEXT NULL,
    booking_token TEXT NULL,
    is_favourite BOOLEAN NOT NULL DEFAULT FALSE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_itineraries_search
        FOREIGN KEY (search_id) REFERENCES searches(search_id) ON DELETE CASCADE,
    CONSTRAINT uq_itineraries_search_key UNIQUE (search_id, itinerary_key),
    INDEX idx_itineraries_search_price (search_id, total_price)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS flight_segments (
    segment_id INT AUTO_INCREMENT PRIMARY KEY,
    itinerary_id INT NOT NULL,
    segment_order SMALLINT NOT NULL,
    airline VARCHAR(100) NOT NULL,
    flight_number VARCHAR(30) NULL,
    departure_airport VARCHAR(10) NOT NULL,
    departure_airport_name VARCHAR(150) NULL,
    departure_time_text VARCHAR(32) NULL,
    departure_datetime DATETIME NULL,
    departure_terminal VARCHAR(20) NULL,
    arrival_airport VARCHAR(10) NOT NULL,
    arrival_airport_name VARCHAR(150) NULL,
    arrival_time_text VARCHAR(32) NULL,
    arrival_datetime DATETIME NULL,
    arrival_terminal VARCHAR(20) NULL,
    duration_minutes INT NULL,
    airplane VARCHAR(100) NULL,
    legroom VARCHAR(40) NULL,
    travel_class VARCHAR(40) NULL,
    often_delayed BOOLEAN NOT NULL DEFAULT FALSE,
    overnight BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_segments_itinerary
        FOREIGN KEY (itinerary_id) REFERENCES itineraries(itinerary_id) ON DELETE CASCADE,
    CONSTRAINT uq_segments_itinerary_order UNIQUE (itinerary_id, segment_order),
    INDEX idx_segments_airline (airline)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS layovers (
    layover_id INT AUTO_INCREMENT PRIMARY KEY,
    itinerary_id INT NOT NULL,
    after_segment_order SMALLINT NOT NULL,
    airport_code VARCHAR(10) NOT NULL,
    airport_name VARCHAR(150) NULL,
    duration_minutes INT NULL,
    overnight BOOLEAN NOT NULL DEFAULT FALSE,
    CONSTRAINT fk_layovers_itinerary
        FOREIGN KEY (itinerary_id) REFERENCES itineraries(itinerary_id) ON DELETE CASCADE,
    INDEX idx_layovers_itinerary (itinerary_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS booking_options (
    booking_option_id INT AUTO_INCREMENT PRIMARY KEY,
    itinerary_id INT NOT NULL,
    provider_name VARCHAR(120) NOT NULL,
    price DECIMAL(12, 2) NULL,
    currency CHAR(3) NOT NULL,
    booking_url TEXT NULL,
    option_title VARCHAR(120) NULL,
    fare_details_json JSON NULL,
    retrieved_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_booking_options_itinerary
        FOREIGN KEY (itinerary_id) REFERENCES itineraries(itinerary_id) ON DELETE CASCADE,
    INDEX idx_booking_options_itinerary (itinerary_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS api_audit (
    audit_id INT AUTO_INCREMENT PRIMARY KEY,
    correlation_id VARCHAR(64) NOT NULL,
    search_id INT NULL,
    endpoint_action VARCHAR(40) NOT NULL,
    outcome VARCHAR(20) NOT NULL,
    status_category VARCHAR(40) NOT NULL,
    http_status INT NULL,
    latency_ms INT NOT NULL DEFAULT 0,
    cache_hit BOOLEAN NOT NULL DEFAULT FALSE,
    error_summary VARCHAR(500) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_api_audit_search
        FOREIGN KEY (search_id) REFERENCES searches(search_id) ON DELETE SET NULL,
    INDEX idx_api_audit_created_at (created_at),
    INDEX idx_api_audit_outcome (outcome, status_category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS saved_routes (
    saved_route_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NULL,
    origin_iata VARCHAR(10) NOT NULL,
    destination_iata VARCHAR(10) NOT NULL,
    trip_type TINYINT NOT NULL DEFAULT 2,
    cabin_class TINYINT NOT NULL DEFAULT 1,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    label VARCHAR(120) NULL,
    is_favourite BOOLEAN NOT NULL DEFAULT TRUE,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_saved_routes_user
        FOREIGN KEY (user_id) REFERENCES app_users(user_id) ON DELETE CASCADE,
    INDEX idx_saved_routes_user (user_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS price_watches (
    watch_id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NULL,
    origin_iata VARCHAR(10) NOT NULL,
    destination_iata VARCHAR(10) NOT NULL,
    outbound_date DATE NOT NULL,
    return_date DATE NULL,
    trip_type TINYINT NOT NULL DEFAULT 2,
    cabin_class TINYINT NOT NULL DEFAULT 1,
    currency CHAR(3) NOT NULL DEFAULT 'INR',
    target_price DECIMAL(12, 2) NOT NULL,
    last_observed_price DECIMAL(12, 2) NULL,
    last_checked_at DATETIME NULL,
    is_active BOOLEAN NOT NULL DEFAULT TRUE,
    notify_email VARCHAR(160) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    CONSTRAINT fk_price_watches_user
        FOREIGN KEY (user_id) REFERENCES app_users(user_id) ON DELETE CASCADE,
    INDEX idx_price_watches_active (is_active, outbound_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
