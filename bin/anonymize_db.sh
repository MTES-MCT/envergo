#!/bin/bash
# Pseudonymize or anonymize personal data in the database at the given url.
#
# Modes:
# - pseudonymization: rewrites contact data (emails, names, phones,
#   companies) and removes secrets (passwords, sessions, OTP keys, tokens),
#   keeping business data so the copy still runs the application (review
#   apps, local dev).
# - anonymization: pseudonymization, plus the removal of every personal,
#   sensitive or geolocated datum that statistics do not need (stats copy).
#   The result is no longer meant to run the application.
#
# The SQL lives in bin/sql/. Personal columns are listed explicitly: a new
# model field holding personal data must be added there, or it reaches every
# copy untouched.
#
# IRREVERSIBLE. The target must always be a disposable copy, never
# production. The url is a mandatory explicit argument so that every caller
# names its target deliberately; automated callers must only ever hold
# credentials that cannot reach production (see README, section
# "Anonymisation d'une base de données").

set -euo pipefail

usage() {
    echo "Usage: $0 --mode=pseudonymization|anonymization <database-url>" >&2
    exit 1
}

if [ $# -ne 2 ]; then
    usage
fi
case "$1" in
    --mode=pseudonymization) MODE=pseudonymization ;;
    --mode=anonymization) MODE=anonymization ;;
    *) usage ;;
esac
DB_URL="$2"

# On Scalingo, dbclient-fetcher installs psql outside the PATH.
PSQL_BIN="${PSQL_BIN:-psql}"

# Identify the target by asking the server itself, not by parsing the url.
db_name=$("$PSQL_BIN" "$DB_URL" -tA -c 'SELECT current_database()')

# Interactive runs must confirm the target by name; automated callers have
# no tty and are covered by the credential rule in the header.
if [ -t 0 ]; then
    echo "About to IRREVERSIBLY process (mode: $MODE) this database:"
    "$PSQL_BIN" "$DB_URL" --quiet -c '\conninfo'
    read -r -p "Type the database name to confirm: " answer
    if [ "$answer" != "$db_name" ]; then
        echo "Confirmation failed, aborting." >&2
        exit 1
    fi
fi

# All files run in a single session (functions.sql defines the pg_temp
# functions the others use) and a single transaction: a failure leaves the
# base untouched.
SQL_DIR="$(dirname "$0")/sql"
sql_files=(-f "$SQL_DIR/functions.sql" -f "$SQL_DIR/pseudonymization.sql")
if [ "$MODE" = anonymization ]; then
    sql_files+=(-f "$SQL_DIR/anonymization.sql")
fi

echo "Processing database '$db_name' (mode: $MODE)..."

"$PSQL_BIN" "$DB_URL" --quiet --single-transaction --set ON_ERROR_STOP=1 "${sql_files[@]}" >/dev/null

echo "Processing complete (mode: $MODE)."
