# Shared helpers for deploy.sh, db-roles.sh and restore-seed.sh (sourced, not run).
# Callers cd into deploy/vm first and may set AGRICOOP_ENV_FILE.

ENV_FILE=${AGRICOOP_ENV_FILE:-/opt/agricoop/.env.prod}
STATE_DIR=$(dirname "$ENV_FILE")

log() { printf '\n==> %s\n' "$*"; }

# Value of a key in the env file (empty when absent).
env_get() { grep -E "^$1=" "$ENV_FILE" 2>/dev/null | tail -1 | cut -d= -f2- || true; }

# Adds or replaces a key in the env file (keeps its mode 600).
env_set() {
  if grep -qE "^$1=" "$ENV_FILE"; then
    sed -i "s|^$1=.*|$1=$2|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$1" "$2" >>"$ENV_FILE"
  fi
}

# The image tag of the running stack, so that `up` outside deploy.sh reuses the deployed images.
if [ -z "${IMAGE_TAG:-}" ]; then
  IMAGE_TAG=$(docker inspect --format '{{.Config.Image}}' agricoop-prod-api-1 2>/dev/null | cut -d: -f2 || true)
  export IMAGE_TAG=${IMAGE_TAG:-prod}
fi

# docker-compose.analytics.yml (the API reads the gold layer) once restore-seed.sh has built it.
compose() {
  local files=(-f docker-compose.prod.yml)
  [ "$(env_get ANALYTICS_ENABLED)" = 1 ] && files+=(-f docker-compose.analytics.yml)
  docker compose --env-file "$ENV_FILE" "${files[@]}" "$@"
}

psql_agricoop() { compose exec -T postgres psql -v ON_ERROR_STOP=1 -U agricoop -d agricoop -q "$@"; }

# contracts/migrations/*.sql: additions agreed with the data plane outside schema.sql
# (e.g. prevision_produit). Written to be re-run (IF NOT EXISTS / OR REPLACE): applied on every deploy.
apply_migrations() {
  local f
  for f in ../../contracts/migrations/*.sql; do
    [ -f "$f" ] || continue
    echo "migration $(basename "$f")"
    psql_agricoop <"$f"
  done
}
