#!/usr/bin/env bash
# Database roles for the data plane, on the VM. Idempotent: deploy.sh and restore-seed.sh run it.
#
# - pipeline_azure: the data plane's loaders (data/pipelines/charger_*.py), run by cron on the VM
#   and connecting to 127.0.0.1:5432. Reads what they check (cooperative, produit, client,
#   qr_code, unite; never client_pii), writes public.prevision_produit, and owns the gold tables
#   it loads (gold.segment_client, gold.alerte_qr: the loaders DELETE then INSERT in them).
# - analytics_reader: the API's read-only role on the gold schema (data/bi/04_role_lecture.sql),
#   with the VM's password instead of the local default. Also reads what pipeline_azure creates.
#
# Passwords: PIPELINE_AZURE_PASSWORD (generated here on the first run) and
# ANALYTICS_READER_PASSWORD, both in the env file only. Never printed.
#   bash deploy/vm/db-roles.sh
set -euo pipefail

cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

if [ -z "$(env_get PIPELINE_AZURE_PASSWORD)" ]; then
  env_set PIPELINE_AZURE_PASSWORD "$(openssl rand -hex 24)"
fi

log 'Database roles (pipeline_azure, analytics_reader)'
psql_agricoop -v pipeline_pw="$(env_get PIPELINE_AZURE_PASSWORD)" \
  -v reader_pw="$(env_get ANALYTICS_READER_PASSWORD)" <<'SQL'
DO $$ BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'pipeline_azure') THEN
    CREATE ROLE pipeline_azure LOGIN;
  END IF;
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'analytics_reader') THEN
    CREATE ROLE analytics_reader LOGIN;
  END IF;
END $$;
ALTER ROLE pipeline_azure PASSWORD :'pipeline_pw';
ALTER ROLE analytics_reader PASSWORD :'reader_pw';

-- pipeline_azure. CREATE on the database: the loaders run CREATE SCHEMA IF NOT EXISTS gold,
-- which checks that right even when the schema exists.
GRANT CONNECT, CREATE ON DATABASE agricoop TO pipeline_azure;
GRANT USAGE ON SCHEMA public TO pipeline_azure;
GRANT SELECT ON public.cooperative, public.produit, public.client, public.qr_code, public.unite
  TO pipeline_azure;
CREATE SCHEMA IF NOT EXISTS gold;
GRANT USAGE, CREATE ON SCHEMA gold TO pipeline_azure;
DO $$ BEGIN
  IF to_regclass('public.prevision_produit') IS NOT NULL THEN
    GRANT SELECT, INSERT, UPDATE, DELETE ON public.prevision_produit TO pipeline_azure;
  END IF;
  IF to_regclass('gold.segment_client') IS NOT NULL THEN
    ALTER TABLE gold.segment_client OWNER TO pipeline_azure;
  END IF;
  IF to_regclass('gold.alerte_qr') IS NOT NULL THEN
    ALTER TABLE gold.alerte_qr OWNER TO pipeline_azure;
  END IF;
END $$;

-- analytics_reader: the gold schema only (data/bi/04_role_lecture.sql).
GRANT CONNECT ON DATABASE agricoop TO analytics_reader;
GRANT USAGE ON SCHEMA gold TO analytics_reader;
GRANT SELECT ON ALL TABLES IN SCHEMA gold TO analytics_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA gold GRANT SELECT ON TABLES TO analytics_reader;
ALTER DEFAULT PRIVILEGES FOR ROLE pipeline_azure IN SCHEMA gold GRANT SELECT ON TABLES TO analytics_reader;
DO $$ BEGIN
  IF to_regprocedure('gold.f_risque_invendus(date)') IS NOT NULL THEN
    ALTER FUNCTION gold.f_risque_invendus(date) SECURITY DEFINER SET search_path = public, gold;
  END IF;
END $$;
SQL
echo 'pipeline_azure and analytics_reader up to date (passwords in the env file).'
