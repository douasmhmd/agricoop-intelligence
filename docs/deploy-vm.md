# Deploying the demo to one VM (Google Cloud or Oracle Cloud)

One Ubuntu 24.04 VM in Madrid (the closest region to Morocco), running the operational plane with
Docker Compose behind Caddy (automatic HTTPS). Azure stays the analytical plane (Databricks,
ADLS, ML); the VM only needs outbound HTTPS to reach it. Two ways to create the VM, then the same
deploy:

- **Google Cloud** (`deploy/vm/gcp-create-vm.sh`): `e2-standard-2` (2 vCPU / 8 GB, amd64) in
  `europe-southwest1`. Covered by the free-trial credit; no capacity issues.
- **Oracle Cloud** (`infra/terraform/oci`): `VM.Standard.A1.Flex` (arm64, Always Free) in the
  tenancy's home region. Free, but Always Free A1 capacity is often exhausted.

| URL                     | What                                |
| ----------------------- | ----------------------------------- |
| `https://shop.<DOMAIN>` | Storefront (`apps/web`)             |
| `https://app.<DOMAIN>`  | Back office (`apps/backoffice`)     |
| `https://auth.<DOMAIN>` | Keycloak sign-in (theme `agricoop`) |

Without a domain, `DOMAIN` is `<public IP with dashes>.sslip.io` (e.g. `141-147-10-20.sslip.io`):
sslip.io resolves those names to the IP, so Let's Encrypt works with no DNS setup.

## What is deployed, what is not

| Deployed                                                                      | Not deployed                                     |
| ----------------------------------------------------------------------------- | ------------------------------------------------ |
| `caddy` (only public service: 80/443)                                         | Redpanda Console                                 |
| `web`, `backoffice` (nginx images; proxy `/api/v1`, `/qr/v1` to the services) | Python pseudonymiser, data pipelines (host, §11) |
| `api`, `qr` (NestJS; internal only)                                           | Azure, Databricks, ML, `infra/terraform/azure`   |
| `keycloak` 26.8 (`start --optimized`, theme baked in, own database)           | Helm / OKE                                       |
| `postgres` 16 (`schema.sql`, `contracts/migrations`, `apps/dev/seed`)         | Gold layer until the seed dump is restored (§10) |
| `mailpit` (internal SMTP sink: e-mails are caught, never delivered)           | Power BI (stays in demo mode)                    |
| `redpanda` (one broker) and `outbox-relay` (outbox → `agricoop.events`)       |                                                  |

- The API and QR service do not use Kafka: they write their events to the `outbox` table, and
  `outbox-relay` publishes them to Redpanda (topic `agricoop.events`, key `coop_id`). What happens
  next (pseudonymisation, upload to Azure bronze) belongs to the data plane (§11).
- Until the data plane's seed dump is restored (§10), the back-office analytics pages say the
  analytics are unavailable: the gold views read COOP01's history from that dump.
- Only Caddy listens publicly. The API, the QR service and Mailpit's SMTP are on the internal
  Docker network; Postgres (`127.0.0.1:5432`) and Redpanda (`127.0.0.1:19092`) also listen on the
  VM's loopback for the data plane's scripts (§10, §11); Keycloak's admin console (`127.0.0.1:8080`) and Mailpit's UI
  (`127.0.0.1:8025`) are reachable through an SSH tunnel only. `/admin` on `auth.<DOMAIN>` is
  blocked.

## Files

| File                                     | Role                                                                            |
| ---------------------------------------- | ------------------------------------------------------------------------------- |
| `deploy/vm/gcp-create-vm.sh`             | Google Cloud: VPC, firewall (22 from your IP, 80/443 public), static IP, VM     |
| `deploy/vm/cloud-init.yaml`              | Google Cloud: first boot (Docker, the `ubuntu` user)                            |
| `infra/terraform/oci/`                   | Oracle Cloud: VCN, public subnet, NSG, VM + cloud-init (Docker)                 |
| `deploy/vm/docker-compose.prod.yml`      | The stack (hardening, health checks, memory limits, log rotation)               |
| `deploy/vm/Caddyfile`                    | Reverse proxy and certificates                                                  |
| `deploy/vm/keycloak.Dockerfile`          | Keycloak production image with the login theme (built with Maven inside Docker) |
| `deploy/vm/render-realm.py`              | Production realm from the dev realm: public URLs, no `agricoop-dev-cli`         |
| `deploy/vm/postgres-init/`               | Keycloak's role and database (first Postgres start)                             |
| `deploy/vm/.env.prod.example`            | Settings (placeholders). The real file: `/opt/agricoop/.env.prod` on the VM     |
| `deploy/vm/ship.sh`                      | From your machine: send the committed code to the VM, then deploy               |
| `deploy/vm/deploy.sh`                    | On the VM: secrets (first run), realm, build, seed, `up -d --wait`              |
| `deploy/vm/setup-host.sh`                | On the VM, once: open 80/443 in the host firewall, backup cron                  |
| `deploy/vm/backup.sh`                    | `pg_dump` of both databases, 7 days kept                                        |
| `deploy/vm/db-roles.sh`                  | Roles `pipeline_azure` (data-plane loaders) and `analytics_reader` (API, gold)  |
| `deploy/vm/restore-seed.sh`              | Loads the data plane's seed dump (COOP01, gold), then turns analytics on        |
| `deploy/vm/docker-compose.analytics.yml` | Gives the API `ANALYTICS_DATABASE_URL` once `ANALYTICS_ENABLED=1`               |
| `deploy/vm/lib.sh`                       | Helpers shared by the scripts above (env file, compose, migrations)             |

Images are **built on the VM** (no registry): the four app images and Keycloak build one after
another in a few minutes on 2 vCPUs / 8 GB, and no registry credentials or CI changes are
needed. Moving to images built by GitHub Actions and pushed to GHCR is the next step if builds
get slow (the Dockerfiles are already multi-arch).

## 1a. Create the VM on Google Cloud

Prerequisites: a Google Cloud project with billing enabled (the free trial's project works), the
[gcloud CLI](https://cloud.google.com/sdk/docs/install) signed in (`gcloud auth login`), Git Bash
on Windows. From the repository root:

```sh
PROJECT=<project id> SSH_KEY=~/.ssh/agricoop_ssh deploy/vm/gcp-create-vm.sh
```

It creates (idempotent) the `agricoop-vpc` network, the firewall rules (80/443 from anywhere, 22
from your current public IP only), a static IP and the VM, creates the SSH key pair if missing,
and prints the `ship.sh` command. `ADMIN_IP=<ip>` overrides the detected IP; when your IP changes,
run the script again (it updates the SSH rule) or
`gcloud compute firewall-rules update agricoop-allow-ssh --source-ranges=<ip>/32`.

Cost: the VM, its 50 GB disk and the static IP come to roughly USD 60–70 a month in Madrid (check the pricing page), taken
from the trial credit. `gcloud compute instances stop agricoop-app-server --zone europe-southwest1-a`
stops the VM charge (disk and IP are still billed); deleting the project removes everything.

## 1b. Create the VM on Oracle Cloud (Terraform)

Prerequisites on your machine: Terraform ≥ 1.6, an OCI API key in `~/.oci/config` (profile
`DEFAULT`), and an SSH key pair at `~/.oci/agricoop_ssh` / `~/.oci/agricoop_ssh.pub`
(`compute.tf` reads the public key from there):

```sh
ssh-keygen -t ed25519 -f ~/.oci/agricoop_ssh -C agricoop
```

Create `infra/terraform/oci/terraform.tfvars` (git-ignored, never commit it):

```hcl
oci_region     = "eu-madrid-1"          # the identifier of your region (OCI console → Regions)
compartment_id = "ocid1.compartment.oc1..xxxx"
admin_ip_cidr  = "203.0.113.7/32"       # your current public IP: SSH is only open to it
```

```sh
terraform -chdir=infra/terraform/oci init
terraform -chdir=infra/terraform/oci plan -out agricoop.tfplan
terraform -chdir=infra/terraform/oci apply agricoop.tfplan
terraform -chdir=infra/terraform/oci output instance_public_ip
```

- **Always Free** A1 instances can only be created in the tenancy's **home region**.
- `Out of host capacity` is common for A1 in busy regions: run `apply` again later, or ask for a
  smaller shape with a local, uncommitted override file next to `compute.tf` (the stack runs on
  1 OCPU / 6 GB too; `setup-host.sh` adds 4 GB of swap for the builds):

  ```hcl
  # infra/terraform/oci/compute_override.tf (keep it out of git: .git/info/exclude)
  resource "oci_core_instance" "app" {
    shape_config {
      ocpus         = 1
      memory_in_gbs = 6
    }
  }
  ```

- cloud-init installs Docker; `ship.sh` waits for it, so you can deploy right after `apply`.
- Use `SSH_KEY=~/.oci/agricoop_ssh` in the commands below.
- If your public IP changes, SSH is refused: update `admin_ip_cidr` and `apply` again.

## 2. First deploy

From the repository root on your machine (Git Bash on Windows), on a clean commit:

```sh
SSH_KEY=~/.ssh/agricoop_ssh deploy/vm/ship.sh ubuntu@<PUBLIC_IP>
```

`ship.sh` streams the commit (`git archive`, without `data/`) to `/opt/agricoop/app`, runs
`setup-host.sh` with sudo (idempotent: opens 80/443 in the host firewall, installs the backup
cron, adds 4 GB of swap) and then `deploy.sh`, which on the first run:

1. creates `/opt/agricoop/.env.prod` (mode 600) with random secrets and
   `DOMAIN=<ip-with-dashes>.sslip.io` (pass `DOMAIN=example.ma` to `ship.sh` for your own domain,
   after creating A records `shop`, `app`, `auth` → the VM's IP);
2. renders the production realm into `deploy/vm/generated/`;
3. builds `api`, `qr`, `web`, `backoffice`, `keycloak` (one at a time);
4. starts Postgres (schema on the empty volume), runs the demo seed, starts everything and waits
   until every service is healthy.

Caddy then obtains the certificates (a few seconds after port 80/443 are reachable).

Demo users (`client.demo`, `manager.coop02`, `manager.coop01`, `revendeur.demo`, `admin.saas`)
share one password, generated on the VM:

```sh
ssh -i ~/.ssh/agricoop_ssh ubuntu@<PUBLIC_IP> 'grep ^KC_DEMO_PASSWORD /opt/agricoop/.env.prod'
```

### Checks

```sh
# On the VM: service health (internal endpoints)
cd /opt/agricoop/app/deploy/vm
c() { docker compose --env-file /opt/agricoop/.env.prod -f docker-compose.prod.yml "$@"; }
c ps
c exec api wget -qO- http://127.0.0.1:3000/health/ready
c exec qr  wget -qO- http://127.0.0.1:3001/health/ready
# From anywhere
curl -fsS https://shop.<DOMAIN>/healthz https://app.<DOMAIN>/healthz
```

End-to-end (from your machine; creates an order, a product and a lot in COOP02):

```sh
E2E_WEB_URL=https://shop.<DOMAIN> E2E_BACKOFFICE_URL=https://app.<DOMAIN> \
KC_DEMO_PASSWORD='<from the VM>' pnpm --filter @agricoop/e2e e2e
```

## 3. Update

Commit, then run `ship.sh` again. Images are tagged with the commit (`agricoop/api:<sha>`);
`/opt/agricoop/deployments.log` lists what was deployed when. The database, the secrets file and
the certificates are kept.

## 4. Rollback

Previous images stay on the VM. Restart on them without rebuilding:

```sh
docker images agricoop/api              # tags = deployed commits
bash /opt/agricoop/app/deploy/vm/deploy.sh --rollback <sha>
```

Or check the old commit out locally and `ship.sh` it (full rebuild, mostly cached). The database
schema is `contracts/db/schema.sql` and never migrates, so rolling back the code is safe for the
data. Free disk space from time to time: `docker image prune -a --filter "until=336h"`.

## 5. Logs

```sh
c logs -f --tail 100 api        # also qr, web, backoffice, keycloak, caddy, postgres
```

Logs rotate at 10 MB × 5 files per container. Neither Caddy nor nginx logs client IP addresses
(Law 09-08); the services log no personal data.

## 6. Admin consoles (SSH tunnel)

```sh
ssh -i ~/.ssh/agricoop_ssh -L 8080:127.0.0.1:8080 -L 8025:127.0.0.1:8025 ubuntu@<PUBLIC_IP>
```

- Keycloak: <http://127.0.0.1:8080/admin> — user `admin`, password `KC_ADMIN_PASSWORD`.
- Mailpit (every e-mail the API and Keycloak send): <http://127.0.0.1:8025>.

## 7. Backup and restore

`setup-host.sh` installs a daily backup at 03:15 (VM time, Africa/Casablanca):
`/opt/agricoop/backups/<UTC stamp>-agricoop.dump` and `-keycloak.dump`, 7 days kept, log in
`backup.log`. Run one now with `bash /opt/agricoop/app/deploy/vm/backup.sh`. Copy them off the VM
if they matter: `scp -i ~/.ssh/agricoop_ssh 'ubuntu@<IP>:/opt/agricoop/backups/*.dump' .`

Restore (stops the services that write, restores, restarts):

```sh
cd /opt/agricoop/app/deploy/vm
c stop api qr keycloak
c exec -T postgres pg_restore -U agricoop -d agricoop --clean --if-exists < /opt/agricoop/backups/<stamp>-agricoop.dump
c exec -T postgres pg_restore -U agricoop -d keycloak --clean --if-exists < /opt/agricoop/backups/<stamp>-keycloak.dump
c up -d --wait
```

## 8. Rotate secrets

Edit `/opt/agricoop/.env.prod` on the VM, then apply as below. `c up -d` recreates the containers
whose settings changed.

| Secret                      | How                                                                                                             |
| --------------------------- | --------------------------------------------------------------------------------------------------------------- |
| `POSTGRES_PASSWORD`         | `c exec postgres psql -U agricoop -c "ALTER USER agricoop PASSWORD '<new>'"`, edit the file, `c up -d`          |
| `KEYCLOAK_DB_PASSWORD`      | `c exec postgres psql -U agricoop -c "ALTER ROLE keycloak PASSWORD '<new>'"`, edit the file, `c up -d keycloak` |
| `KC_PROVISIONER_SECRET`     | Admin console → Clients → `agricoop-provisioner` → Credentials → Regenerate; put it in the file; `c up -d api`  |
| `KC_API_CLIENT_SECRET`      | Same for `agricoop-api` (no service uses it today); keep the file in sync                                       |
| `KC_ADMIN_PASSWORD`         | Only used on Keycloak's first start: change it in the admin console (master realm → Users → admin)              |
| `KC_DEMO_PASSWORD`          | Only used at the realm import: reset each demo user's password in the admin console, update the file            |
| `PAYMENT_MOCK_SECRET`       | Edit the file, `c up -d api` (payments in progress at that moment fail their signature check)                   |
| `PIPELINE_AZURE_PASSWORD`   | Edit the file, `bash deploy/vm/db-roles.sh`, give the new value to the data plane (their `.env`)                |
| `ANALYTICS_READER_PASSWORD` | Edit the file, `bash deploy/vm/db-roles.sh`, `c up -d api`                                                      |

## 9. Changing the domain or the realm

`--import-realm` only creates the realm on Keycloak's first start; later deploys keep the realm
in the database (users who registered are kept). After changing `DOMAIN` in the env file and
re-running `deploy.sh`, update the URLs of `agricoop-web` and `agricoop-backoffice` (Valid
redirect URIs, Web origins, Valid post logout redirect URIs) in the admin console. To start the
realm over instead (loses registered users), delete it in the admin console and restart Keycloak.

Self-registration stays open as in the dev realm, but the verification e-mail ends up in Mailpit:
new accounts cannot finish signing up. Use the demo users, or add a real SMTP server to the realm.

## 10. Data plane: seed dump, analytics and the Azure loaders

**Seed dump (COOP01 and the gold layer).** The VM starts with COOP02's demo data only. The data
plane's `agricoop_seed.dump` (all tables with COOP01, ML outputs, gold views; it contains
`client_pii`: share it privately, never in git) is loaded with:

```sh
scp -i ~/.oci/agricoop_ssh agricoop_seed.dump ubuntu@<IP>:/opt/agricoop/
ssh -i ~/.oci/agricoop_ssh ubuntu@<IP> 'bash /opt/agricoop/app/deploy/vm/restore-seed.sh /opt/agricoop/agricoop_seed.dump'
```

It backs up first, replaces the `agricoop` database (Keycloak's is kept), applies
`contracts/migrations`, re-seeds COOP02, sets the roles, writes `ANALYTICS_ENABLED=1` and restarts
the API with `docker-compose.analytics.yml`: the back-office analytics pages then work.

**Loaders (Azure gold → PostgreSQL).** The data plane installs `data/pipelines/charger_*.py` in
`/opt/agricoop/pipelines` (never in `/opt/agricoop/app`, which each deploy replaces) with its own
`.env` (mode 600) and a Monday 07:00 cron. They connect as `pipeline_azure` on
`127.0.0.1:5432`; its password is `PIPELINE_AZURE_PASSWORD` in `/opt/agricoop/.env.prod`, handed
over privately. `db-roles.sh` (run by every deploy and by `restore-seed.sh`) gives it: SELECT on
`cooperative`, `produit`, `client`, `qr_code`, `unite` (never `client_pii`); writes on
`prevision_produit`; ownership of `gold.segment_client` and `gold.alerte_qr`, whose rows
`analytics_reader` can read.

**SSH for a teammate.** Add their public key to `~ubuntu/.ssh/authorized_keys` and their IP as a
second NSG rule (a local, uncommitted `.tf` file next to the Terraform code, like
`compute_override.tf`).

## 11. Event stream: outbox → Redpanda → Azure bronze

The API and QR service write `commande_creee`, `stock_modifie` and `qr_scanne` to the `outbox`
table. `outbox-relay` publishes them to Redpanda (`agricoop.events`; invalid rows go to
`agricoop.events.dead_letter` without payload) and marks them `publie`. Redpanda keeps its data
in the `redpanda_data` volume (7-day retention by default).

From there the data plane runs on the host, from `/opt/agricoop/pipelines` (same rule as §10):

1. `pseudonymiseur.py` reads `agricoop.events` (consumer group `pseudonymisation`) with
   `AGRICOOP_BROKERS=127.0.0.1:19092`, replaces `client_id` with an HMAC token
   (`AGRICOOP_CLE_PSEUDO`, which never leaves the VM), publishes to `agricoop.events.pseudo` and
   writes `bronze/date=…/evenements.jsonl` under `AGRICOOP_BRONZE`;
2. `envoyer_bronze.py` uploads finished days to the ADLS `bronze` container with its own
   service principal (`sp-agricoop-oci-bronze`, bronze container only).

Only pseudonymised events leave OCI. Never run `data/pipelines/relais_outbox.py` while
`outbox-relay` runs (one relay at a time).

Checks on the VM:

```sh
cd /opt/agricoop/app/deploy/vm
docker compose --env-file /opt/agricoop/.env.prod -f docker-compose.prod.yml exec redpanda rpk topic list
docker compose --env-file /opt/agricoop/.env.prod -f docker-compose.prod.yml exec redpanda   rpk topic consume agricoop.events -n 3 -o -3      # last three events
curl -s 127.0.0.1:3002/metrics | grep -i outbox     # relay counters
```

## Resources

Memory limits (caps, not reservations): Postgres 1.5 GB, Keycloak 1.5 GB (heap ≤ 65 %), API
768 MB, QR 512 MB, Redpanda 1 GB (512 MB for the broker itself), relay 256 MB, Caddy 256 MB,
nginx ×2 and Mailpit 128 MB each, about 6 GB in total. At rest
the stack uses far less (Keycloak ~0.6 GB, the rest a few hundred MB), so it also runs on OCI's
1 OCPU / 6 GB shape (4 GB is the practical minimum); the 4 GB swap file covers image builds during updates.

## Troubleshooting

- **No certificate / site unreachable:** port 80 must reach Caddy for Let's Encrypt. Check the
  cloud firewall (Google Cloud: `agricoop-allow-web`; OCI: the NSG) and, on OCI, the host firewall (`sudo iptables -L INPUT -n --line-numbers`: the 80/443
  ACCEPT lines must come before the REJECT; re-run `setup-host.sh`). `c logs caddy` shows ACME errors.
- **"Invalid parameter: redirect_uri" on sign-in:** the realm's client URLs do not match the
  domain (see "Changing the domain").
- **API 401 on every call:** `OIDC_ISSUER` must equal the token issuer, `https://auth.<DOMAIN>/realms/agricoop`.
- **Keycloak restarts in a loop:** `c logs keycloak`; usually the database password
  (`KEYCLOAK_DB_PASSWORD` only applies when the Postgres volume is created).
