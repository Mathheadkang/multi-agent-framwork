#!/usr/bin/env bash
# Creates application non-root DB user and grants privileges.
# Runs automatically via docker-entrypoint-initdb.d on first PostgreSQL start.

set -euo pipefail

: "${APP_DB_USER:?APP_DB_USER must be set}"
: "${APP_DB_PASSWORD:?APP_DB_PASSWORD must be set}"
: "${POSTGRES_DB:?POSTGRES_DB must be set}"

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_roles WHERE rolname = '${APP_DB_USER}') THEN
            CREATE ROLE "${APP_DB_USER}" WITH LOGIN PASSWORD '${APP_DB_PASSWORD}';
        END IF;
    END
    \$\$;

    GRANT ALL PRIVILEGES ON DATABASE "${POSTGRES_DB}" TO "${APP_DB_USER}";
    ALTER DATABASE "${POSTGRES_DB}" OWNER TO "${APP_DB_USER}";
EOSQL

# Create a default database for the postgres superuser to avoid connection errors
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" <<-EOSQL
    DO \$\$
    BEGIN
        IF NOT EXISTS (SELECT FROM pg_catalog.pg_database WHERE datname = '${POSTGRES_USER}') THEN
            CREATE DATABASE "${POSTGRES_USER}" OWNER "${POSTGRES_USER}";
        END IF;
    END
    \$\$;
EOSQL

echo "Database user '${APP_DB_USER}' created and granted privileges on '${POSTGRES_DB}'."
