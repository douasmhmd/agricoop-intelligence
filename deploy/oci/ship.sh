#!/usr/bin/env bash
# Run on YOUR machine (Git Bash, macOS, Linux): sends the committed code to the VM, prepares the
# host (setup-host.sh, idempotent) and deploys (deploy.sh).
#
#   deploy/oci/ship.sh ubuntu@<public IP>
#   SSH_KEY=~/.oci/agricoop_ssh deploy/oci/ship.sh ubuntu@141.147.10.20
#   DOMAIN=example.ma deploy/oci/ship.sh ubuntu@<ip>        # own domain (first deploy only)
#
# The repository is private: instead of giving the VM GitHub credentials, the exact commit is
# streamed over SSH (`git archive HEAD`, without data/). Uncommitted changes are NOT shipped.
# First deploy without DOMAIN: <ip with dashes>.sslip.io.
set -euo pipefail

TARGET=${1:?usage: ship.sh user@host}
APP_DIR=${APP_DIR:-/opt/agricoop/app}
ssh_cmd=(ssh -o StrictHostKeyChecking=accept-new)
[ -n "${SSH_KEY:-}" ] && ssh_cmd+=(-i "$SSH_KEY")

cd "$(git rev-parse --show-toplevel)"
revision=$(git rev-parse --short HEAD)
git diff --quiet HEAD -- || echo "warning: uncommitted changes are not shipped (deploying $revision)" >&2

host=${TARGET#*@}
domain=${DOMAIN:-}
if [ -z "$domain" ] && [[ $host =~ ^[0-9]+(\.[0-9]+){3}$ ]]; then
  domain="${host//./-}.sslip.io"
fi

echo "==> Sending $revision to $TARGET:$APP_DIR"
git archive --format=tar HEAD -- . ':(exclude)data' |
  "${ssh_cmd[@]}" "$TARGET" "set -e
    cloud-init status --wait >/dev/null 2>&1 || true   # creates /opt/agricoop on a new VM
    rm -rf '$APP_DIR.new' && mkdir -p '$APP_DIR.new'
    tar -x -C '$APP_DIR.new'
    rm -rf '$APP_DIR' && mv '$APP_DIR.new' '$APP_DIR'"

echo "==> Host setup on $TARGET (firewall, backups, swap; waits for cloud-init's Docker)"
"${ssh_cmd[@]}" "$TARGET" "sudo bash '$APP_DIR/deploy/oci/setup-host.sh'"

echo "==> Deploying on $TARGET"
# DOMAIN only matters on the first deploy (afterwards it is read from the VM's env file).
"${ssh_cmd[@]}" "$TARGET" "cd '$APP_DIR' && AGRICOOP_REVISION='$revision' DOMAIN='$domain' bash deploy/oci/deploy.sh"
