#!/bin/sh
# Runs once, when the database volume is new. The application gets its own role: it owns its database,
# so it can migrate and drop old partitions, but it is not a superuser.
psql -v ON_ERROR_STOP=1 -v password="$AFR_DB_PASSWORD" --username postgres <<'SQL'
CREATE ROLE afr LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD :'password';
CREATE DATABASE afr OWNER afr;
SQL
