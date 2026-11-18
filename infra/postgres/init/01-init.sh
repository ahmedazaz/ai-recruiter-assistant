#!/bin/bash
# Runs once, on the first start of an empty Postgres volume
# (official image: /docker-entrypoint-initdb.d).
#
# Creates two isolated databases, each owned by its own login role:
#   - n8n        : n8n's internal state
#   - recruiter  : application data (candidates, jobs, embeddings)
# Neither role can connect to the other's database.
set -euo pipefail

: "${N8N_DB_NAME:?}" "${N8N_DB_USER:?}" "${N8N_DB_PASSWORD:?}"
: "${RECRUITER_DB_NAME:?}" "${RECRUITER_DB_USER:?}" "${RECRUITER_DB_PASSWORD:?}"

# Values are passed as psql variables (:"ident" / :'literal'), so psql quotes
# them safely. The heredoc is single-quoted, so the shell does not expand it.
psql -v ON_ERROR_STOP=1 \
     --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
     -v n8n_db="$N8N_DB_NAME" -v n8n_user="$N8N_DB_USER" -v n8n_pass="$N8N_DB_PASSWORD" \
     -v rec_db="$RECRUITER_DB_NAME" -v rec_user="$RECRUITER_DB_USER" -v rec_pass="$RECRUITER_DB_PASSWORD" \
     <<-'EOSQL'
	-- n8n
	CREATE ROLE :"n8n_user" LOGIN PASSWORD :'n8n_pass';
	CREATE DATABASE :"n8n_db" OWNER :"n8n_user";
	REVOKE CONNECT ON DATABASE :"n8n_db" FROM PUBLIC;

	-- recruiter
	CREATE ROLE :"rec_user" LOGIN PASSWORD :'rec_pass';
	CREATE DATABASE :"rec_db" OWNER :"rec_user";
	REVOKE CONNECT ON DATABASE :"rec_db" FROM PUBLIC;

	-- pgvector needs superuser to install; the app role then uses it.
	\connect :"rec_db"
	CREATE EXTENSION IF NOT EXISTS vector;
EOSQL

echo "init: created databases '$N8N_DB_NAME' and '$RECRUITER_DB_NAME' with isolated roles; pgvector enabled in '$RECRUITER_DB_NAME'."
