#!/bin/sh
# First start of the database: one role owns the tables, the other one runs the service and owns nothing.
set -eu
psql -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -v owner="$OWNER_PASSWORD" -v service="$SERVICE_PASSWORD" <<'SQL'
CREATE ROLE printos_owner LOGIN PASSWORD :'owner';
CREATE ROLE printos_service LOGIN PASSWORD :'service';
CREATE DATABASE printos OWNER printos_owner;
REVOKE ALL ON DATABASE printos FROM PUBLIC;
GRANT CONNECT ON DATABASE printos TO printos_service;
SQL
