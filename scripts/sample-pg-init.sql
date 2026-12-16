-- Dev only: a least-privilege monitoring login for the sample database.
CREATE ROLE monitor LOGIN PASSWORD 'monitor';
GRANT pg_monitor TO monitor;
