# Sourced by the postgres image entrypoint on the FIRST start only (empty data volume), before
# 10_schema.sql. Keycloak gets its own role and database in the same server, so the business
# database (agricoop) only holds contracts/db/schema.sql.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v kc_password="$KEYCLOAK_DB_PASSWORD" <<'SQL'
CREATE ROLE keycloak LOGIN PASSWORD :'kc_password';
CREATE DATABASE keycloak OWNER keycloak;
SQL
