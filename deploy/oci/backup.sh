#!/usr/bin/env bash
# pg_dump of both databases (business + Keycloak) to the VM's disk, custom format, 7 days kept.
# Run daily by cron (setup-host.sh) or by hand:  bash /opt/agricoop/app/deploy/oci/backup.sh
# Restore: docs/deploy-oci.md → "Backup and restore".
set -euo pipefail

cd "$(dirname "$0")"
ENV_FILE=${AGRICOOP_ENV_FILE:-/opt/agricoop/.env.prod}
BACKUP_DIR=${BACKUP_DIR:-/opt/agricoop/backups}
KEEP_DAYS=${KEEP_DAYS:-7}

compose() { docker compose --env-file "$ENV_FILE" -f docker-compose.prod.yml "$@"; }

mkdir -p "$BACKUP_DIR"
stamp=$(date -u +%Y%m%dT%H%M%SZ)
for db in agricoop keycloak; do
  out="$BACKUP_DIR/$stamp-$db.dump"
  # Written under a temporary name: an interrupted dump never looks like a good one.
  compose exec -T postgres pg_dump -U agricoop -Fc "$db" >"$out.partial"
  mv "$out.partial" "$out"
  echo "$(date -u +%FT%TZ) backup $out ($(du -h "$out" | cut -f1))"
done

find "$BACKUP_DIR" -maxdepth 1 -name '*.dump' -mtime +"$((KEEP_DAYS - 1))" -print -delete
find "$BACKUP_DIR" -maxdepth 1 -name '*.partial' -mmin +60 -delete
