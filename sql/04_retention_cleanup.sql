-- ==============================================================================
-- Data Retention & Cleanup Policy Script
-- Removes expired operational audit records (> 30 days) and search history (> 90 days).
-- Cascading foreign keys cleanly remove dependent itineraries, segments, layovers,
-- and booking_options without leaving orphaned child rows.
-- ==============================================================================

USE flight_intelligence;

DELETE FROM api_audit
WHERE created_at < DATE_SUB(UTC_TIMESTAMP(), INTERVAL 30 DAY);

DELETE FROM searches
WHERE searched_at < DATE_SUB(UTC_TIMESTAMP(), INTERVAL 90 DAY);
