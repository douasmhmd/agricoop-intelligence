#!/usr/bin/env bash
# Loads the data plane's seed dump (COOP01 history, ML outputs, gold views) into the VM's business
# database, like `pnpm db:restore` locally, then re-adds what the apps need and turns on the
# back-office analytics. On the VM, with the dump copied there first (scp; never commit it):
#
#   bash deploy/vm/restore-seed.sh /opt/agricoop/agricoop_seed.dump
#
# Everything in the `agricoop` database is replaced (demo orders placed on the VM are lost);
# Keycloak's database is not touched. backup.sh runs first, so the previous state can be restored.
set -euo pipefail

dump=${1:?usage: restore-seed.sh <path to agricoop_seed.dump>}
[ -f "$dump" ] || { echo "no such file: $dump" >&2; exit 1; }
dump=$(realpath "$dump")
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

log 'Backup of the current databases'
bash backup.sh

log 'Stopping api and qr'
compose stop api qr

log 'Recreating the agricoop database'
compose exec -T postgres psql -v ON_ERROR_STOP=1 -U agricoop -d postgres -q <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity
 WHERE datname = 'agricoop' AND pid <> pg_backend_pid();
DROP DATABASE agricoop;
CREATE DATABASE agricoop OWNER agricoop;
SQL

log "Restoring $(basename "$dump")"
# --no-privileges: the dump's GRANTs name local roles; db-roles.sh sets the VM's grants below.
compose exec -T postgres pg_restore -U agricoop -d agricoop --no-owner --no-privileges \
  --exit-on-error <"$dump"

log 'Migrations, COOP02 demo data, roles'
apply_migrations
compose run --rm db-seed
bash db-roles.sh

log 'Back-office analytics on (API reads the gold layer as analytics_reader)'
env_set ANALYTICS_ENABLED 1
compose up -d --wait --remove-orphans
compose ps --format 'table {{.Service}}\t{{.Status}}'
