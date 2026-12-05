#!/usr/bin/env bash
# Host setup on the VM. Idempotent: ship.sh runs it before every deploy (or by hand:
#   sudo bash /opt/agricoop/app/deploy/vm/setup-host.sh).
#
# 1. Opens 80/443 in the host firewall (needed on OCI, a no-op elsewhere: Google Cloud's Ubuntu
#    images accept everything and filter in the VPC firewall). OCI's images ship iptables rules that REJECT
#    everything but SSH, even when the network security group allows 80/443. The rules are added
#    to /etc/iptables/rules.v4 (restored at boot by netfilter-persistent) and applied now.
#    Only these lines are added: `netfilter-persistent save` would also freeze Docker's own rules.
# 2. Daily database backup at 03:15 (VM time zone: Africa/Casablanca), 7 days kept.
# 3. A 4 GB swap file: image builds during an update run next to the services (matters on the
#    smaller 1 OCPU / 6 GB shape).
set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo 'run with sudo' >&2; exit 1; }
cloud-init status --wait >/dev/null 2>&1 || true   # Docker is installed by cloud-init

RULES=/etc/iptables/rules.v4
OPEN=(
  '-A INPUT -p tcp -m state --state NEW -m tcp --dport 80 -j ACCEPT'
  '-A INPUT -p tcp -m state --state NEW -m tcp --dport 443 -j ACCEPT'
  '-A INPUT -p udp -m udp --dport 443 -j ACCEPT'
)

for rule in "${OPEN[@]}"; do
  # Live rules: insert before the final REJECT of the INPUT chain.
  read -r -a spec <<<"${rule#-A INPUT }"
  if ! iptables -C INPUT "${spec[@]}" 2>/dev/null; then
    reject=$(iptables -L INPUT --line-numbers -n | awk '$2 == "REJECT" { print $1; exit }')
    if [ -n "$reject" ]; then
      iptables -I INPUT "$reject" "${spec[@]}"
    else
      iptables -A INPUT "${spec[@]}"
    fi
  fi
  # Boot rules: same position in rules.v4.
  if [ -f "$RULES" ] && ! grep -qxF -- "$rule" "$RULES"; then
    if grep -q -- '^-A INPUT -j REJECT' "$RULES"; then
      sed -i "0,/^-A INPUT -j REJECT/s//${rule//\//\\/}\n&/" "$RULES"
    else
      echo "warning: no INPUT REJECT line in $RULES; add '$rule' by hand" >&2
    fi
  fi
done
echo 'Firewall: 80/tcp, 443/tcp, 443/udp open (live and at boot).'

# Backups
install -d -o ubuntu -g ubuntu -m 750 /opt/agricoop/backups
cat >/etc/cron.d/agricoop-backup <<'EOF'
# Daily pg_dump of the agricoop and keycloak databases (deploy/vm/backup.sh), 7 days kept.
SHELL=/bin/bash
15 3 * * * ubuntu /opt/agricoop/app/deploy/vm/backup.sh >>/opt/agricoop/backups/backup.log 2>&1
EOF
chmod 644 /etc/cron.d/agricoop-backup
echo 'Backups: daily at 03:15 into /opt/agricoop/backups (cron.d/agricoop-backup).'

# Swap
if ! swapon --show=NAME --noheadings | grep -qx /swapfile; then
  [ -f /swapfile ] || { fallocate -l 4G /swapfile && chmod 600 /swapfile && mkswap /swapfile >/dev/null; }
  swapon /swapfile
fi
grep -q '^/swapfile ' /etc/fstab || echo '/swapfile none swap sw 0 0' >>/etc/fstab
echo "Swap: $(swapon --show=SIZE --noheadings | head -1) on /swapfile."
