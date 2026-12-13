-- ==============================================================================
-- Least-Privilege MySQL Application Account Setup
-- Run as a MySQL DBA/admin user AFTER replacing the placeholder password.
-- NEVER commit real passwords to version control.
-- Also revokes/drops the insecure legacy 'flight_app'@'localhost' account if present.
-- ==============================================================================

-- Remove legacy misconfigured account from starter SQL (had weak password + wrong DB grant)
DROP USER IF EXISTS 'flight_app'@'localhost';

-- Create dedicated least-privilege application account
CREATE USER IF NOT EXISTS 'flight_app_user'@'localhost'
  IDENTIFIED BY 'REPLACE_WITH_STRONG_UNIQUE_PASSWORD';

-- Grant ONLY DML permissions required by the runtime application (no DROP, ALTER, GRANT, SUPER)
GRANT SELECT, INSERT, UPDATE, DELETE
  ON flight_intelligence.*
  TO 'flight_app_user'@'localhost';

FLUSH PRIVILEGES;
