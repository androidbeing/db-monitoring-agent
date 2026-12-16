-- Dev only: a least-privilege monitoring login for the sample database.
CREATE ROLE monitor LOGIN PASSWORD 'monitor';
GRANT pg_monitor TO monitor;
-- Query metrics (FR-COL-010); the container preloads the library (docker-compose.yml).
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;
