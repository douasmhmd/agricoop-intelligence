#!/usr/bin/env bash
# Run on YOUR machine (Git Bash, macOS, Linux) after `gcloud auth login`: creates the deploy VM
# on Google Cloud, then prints the ship.sh command. Idempotent: what already exists is kept.
#
#   PROJECT=<project id> deploy/vm/gcp-create-vm.sh
#   PROJECT=agricoop-demo ADMIN_IP=203.0.113.7 SSH_KEY=~/.ssh/agricoop_ssh deploy/vm/gcp-create-vm.sh
#
# Creates, in REGION (default europe-southwest1 = Madrid, the closest to Morocco):
# - its own VPC network and subnet: the `default` network would also bring default-allow-ssh
#   (SSH from anywhere) and RDP rules;
# - firewall rules: 80/tcp, 443/tcp and 443/udp from anywhere; 22/tcp from ADMIN_IP only;
# - a static external IP, so the sslip.io names (derived from the IP) survive a stop/start;
# - the VM: e2-standard-2 (2 vCPU, 8 GB), Ubuntu 24.04 LTS, 50 GB balanced disk, Shielded VM,
#   cloud-init.yaml as user-data (Docker, the ubuntu user), the SSH key for ubuntu.
# ADMIN_IP defaults to this machine's public IPv4. If it changes (VPN, new network), update the rule:
#   gcloud compute firewall-rules update agricoop-allow-ssh --source-ranges=<new ip>/32
set -euo pipefail

PROJECT=${PROJECT:?usage: PROJECT=<project id> gcp-create-vm.sh}
REGION=${REGION:-europe-southwest1}
ZONE=${ZONE:-$REGION-a}
NAME=${NAME:-agricoop-app-server}
MACHINE=${MACHINE:-e2-standard-2}
SSH_KEY=${SSH_KEY:-$HOME/.ssh/agricoop_ssh}
ADMIN_IP=${ADMIN_IP:-$(curl -fsS https://checkip.amazonaws.com | tr -d '[:space:]')}

here=$(cd "$(dirname "$0")" && pwd)
gc=(gcloud --project "$PROJECT" --quiet)
exists() { "${gc[@]}" "$@" --format='value(name)' >/dev/null 2>&1; }

if [ ! -f "$SSH_KEY.pub" ]; then
  echo "==> No $SSH_KEY.pub: creating an SSH key pair"
  mkdir -p "$(dirname "$SSH_KEY")"
  ssh-keygen -t ed25519 -N '' -C agricoop -f "$SSH_KEY"
fi

echo "==> Compute Engine API"
"${gc[@]}" services enable compute.googleapis.com

echo "==> Network"
exists compute networks describe agricoop-vpc ||
  "${gc[@]}" compute networks create agricoop-vpc --subnet-mode=custom
exists compute networks subnets describe agricoop-subnet --region "$REGION" ||
  "${gc[@]}" compute networks subnets create agricoop-subnet --network=agricoop-vpc \
    --region="$REGION" --range=10.10.0.0/24

echo "==> Firewall (web from anywhere, SSH from $ADMIN_IP)"
exists compute firewall-rules describe agricoop-allow-web ||
  "${gc[@]}" compute firewall-rules create agricoop-allow-web --network=agricoop-vpc \
    --direction=INGRESS --allow=tcp:80,tcp:443,udp:443 --source-ranges=0.0.0.0/0 \
    --target-tags=agricoop-web
if exists compute firewall-rules describe agricoop-allow-ssh; then
  "${gc[@]}" compute firewall-rules update agricoop-allow-ssh --source-ranges="$ADMIN_IP/32"
else
  "${gc[@]}" compute firewall-rules create agricoop-allow-ssh --network=agricoop-vpc \
    --direction=INGRESS --allow=tcp:22 --source-ranges="$ADMIN_IP/32" --target-tags=agricoop-ssh
fi

echo "==> Static IP"
exists compute addresses describe agricoop-ip --region "$REGION" ||
  "${gc[@]}" compute addresses create agricoop-ip --region="$REGION"
ip=$("${gc[@]}" compute addresses describe agricoop-ip --region "$REGION" --format='value(address)')

echo "==> VM $NAME ($MACHINE in $ZONE)"
if ! exists compute instances describe "$NAME" --zone "$ZONE"; then
  "${gc[@]}" compute instances create "$NAME" --zone="$ZONE" --machine-type="$MACHINE" \
    --subnet=agricoop-subnet --address="$ip" --tags=agricoop-web,agricoop-ssh \
    --image-family=ubuntu-2404-lts-amd64 --image-project=ubuntu-os-cloud \
    --boot-disk-size=50GB --boot-disk-type=pd-balanced \
    --shielded-secure-boot --shielded-vtpm --shielded-integrity-monitoring \
    --metadata-from-file=user-data="$here/cloud-init.yaml" \
    --metadata=block-project-ssh-keys=TRUE,ssh-keys="ubuntu:$(cat "$SSH_KEY.pub")"
fi

cat <<EOF

VM ready at $ip (cloud-init installs Docker during the first minutes; ship.sh waits for it).
Deploy:
  SSH_KEY=$SSH_KEY deploy/vm/ship.sh ubuntu@$ip
EOF
