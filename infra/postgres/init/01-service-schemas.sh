#!/usr/bin/env bash
# Runs once, on first start of an empty Postgres volume (docker-entrypoint-initdb.d).
# Creates one login role + one schema per service. Each role owns only its schema and cannot
# use or see any other service's schema. On AWS the same layout is created by the CDK bootstrap
# (phase 6) with passwords from Secrets Manager.
set -euo pipefail

declare -A SERVICES=(
  [market]="svc_market_data:${MARKET_DB_PASSWORD}"
  [fundamentals]="svc_fundamentals:${FUNDAMENTALS_DB_PASSWORD}"
  [analytics]="svc_analytics:${ANALYTICS_DB_PASSWORD}"
  [validation]="svc_validation:${VALIDATION_DB_PASSWORD}"
  [agent]="svc_agent:${AGENT_DB_PASSWORD}"
  [dashboard]="svc_dashboard:${DASHBOARD_DB_PASSWORD}"
  [documents]="svc_documents:${DOCUMENTS_DB_PASSWORD}"
)

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  REVOKE ALL ON DATABASE "$POSTGRES_DB" FROM PUBLIC;
  REVOKE ALL ON SCHEMA public FROM PUBLIC;
SQL

for schema in "${!SERVICES[@]}"; do
  role="${SERVICES[$schema]%%:*}"
  password="${SERVICES[$schema]#*:}"
  psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
       -v role="$role" -v password="$password" -v schema="$schema" -v db="$POSTGRES_DB" <<-'SQL'
    CREATE ROLE :"role" LOGIN PASSWORD :'password' NOSUPERUSER NOCREATEDB NOCREATEROLE;
    GRANT CONNECT ON DATABASE :"db" TO :"role";
    CREATE SCHEMA :"schema" AUTHORIZATION :"role";
    REVOKE ALL ON SCHEMA :"schema" FROM PUBLIC;
    ALTER ROLE :"role" SET search_path = :"schema";
SQL
  echo "created schema ${schema} owned by ${role}"
done

# pgvector for the documents service (RAG). Extensions need a superuser, so the admin installs it
# into the documents schema; svc_documents (search_path=documents) then uses the vector type.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-SQL
  CREATE EXTENSION IF NOT EXISTS vector SCHEMA documents;
SQL
echo "installed pgvector into schema documents"
