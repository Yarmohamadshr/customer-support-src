-- Least-privilege logins (SPEC M-10, DESIGN "Secrets and roles"). Safe to run repeatedly.
-- Run as the admin login with psql, after seed.sql, passing the passwords as variables:
--   psql "$DATABASE_URL" --single-transaction \
--        -v cs_tools_password="$CS_TOOLS_DB_PASSWORD" -v cs_api_password="$CS_API_DB_PASSWORD" \
--        -f db/roles.sql
-- Passwords come from the environment, never from this file.

-- Create each login only if it is missing (\gexec runs the generated statement).
SELECT 'CREATE ROLE cs_tools' WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cs_tools') \gexec
SELECT 'CREATE ROLE cs_api'   WHERE NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'cs_api') \gexec

-- New roles are never superusers; Supabase's admin may not even name that attribute.
ALTER ROLE cs_tools LOGIN NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'cs_tools_password';
ALTER ROLE cs_api   LOGIN NOCREATEDB NOCREATEROLE NOINHERIT PASSWORD :'cs_api_password';

-- Start from nothing, then grant only what each service needs.
REVOKE ALL ON ALL TABLES    IN SCHEMA public FROM cs_tools, cs_api;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM cs_tools, cs_api;
REVOKE CREATE ON SCHEMA public FROM cs_tools, cs_api;
GRANT USAGE ON SCHEMA public TO cs_tools, cs_api;

-- MCP Toolbox: read orders, record action requests. No UPDATE or DELETE anywhere (M-6).
GRANT SELECT ON customer_orders TO cs_tools;
GRANT INSERT ON actions_log     TO cs_tools;
GRANT USAGE  ON SEQUENCE actions_log_id_seq TO cs_tools;

-- API service: check logins, write one row per turn, sum today's spend.
GRANT SELECT         ON users    TO cs_api;
GRANT SELECT, INSERT ON turn_log TO cs_api;
