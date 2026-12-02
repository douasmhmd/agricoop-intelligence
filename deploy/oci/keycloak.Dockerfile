# syntax=docker/dockerfile:1
# Production Keycloak with the "agricoop" login theme baked in (no Maven or JAR on the VM).
# Context: repo root (deploy/oci/docker-compose.prod.yml). Filtered by keycloak.Dockerfile.dockerignore.
#
# 1. theme:  builds apps/keycloak-theme into a theme JAR (vite + keycloakify; keycloakify packages
#            with Maven, installed here). The JAR is platform-independent: built on $BUILDPLATFORM.
# 2. build:  kc.sh build with the production options (Postgres, health) → optimized server.
# 3. final:  `start --optimized` image.
ARG NODE_IMAGE=node:24-bookworm-slim
ARG KEYCLOAK_IMAGE=quay.io/keycloak/keycloak:26.8.2

FROM --platform=$BUILDPLATFORM ${NODE_IMAGE} AS theme-base
RUN apt-get update \
    && apt-get install -y --no-install-recommends maven openjdk-17-jdk-headless \
    && rm -rf /var/lib/apt/lists/*
ENV PNPM_HOME=/pnpm \
    PATH=/pnpm:$PATH \
    COREPACK_ENABLE_DOWNLOAD_PROMPT=0 \
    TURBO_TELEMETRY_DISABLED=1
RUN corepack enable pnpm
WORKDIR /repo

FROM theme-base AS pruner
COPY . .
RUN pnpm dlx turbo@2.11.11 prune @agricoop/keycloak-theme --docker

FROM theme-base AS theme
COPY --from=pruner /repo/out/json/ .
RUN --mount=type=cache,id=pnpm-store,target=/pnpm/store pnpm install --frozen-lockfile
COPY --from=pruner /repo/out/full/ .
# Same script as `pnpm keycloak:theme` (finds mvn on PATH): JAR → apps/keycloak/providers/.
RUN --mount=type=cache,id=keycloakify-m2,target=/root/.m2 \
    node apps/keycloak-theme/scripts/build-jar.mjs

FROM ${KEYCLOAK_IMAGE} AS build
ENV KC_DB=postgres \
    KC_HEALTH_ENABLED=true
COPY --from=theme /repo/apps/keycloak/providers/agricoop-keycloak-theme.jar /opt/keycloak/providers/
RUN /opt/keycloak/bin/kc.sh build

FROM ${KEYCLOAK_IMAGE}
LABEL org.opencontainers.image.title="agricoop-keycloak" \
      org.opencontainers.image.description="AgriCoop Intelligence — Keycloak with the agricoop login theme" \
      org.opencontainers.image.licenses="UNLICENSED"
COPY --from=build /opt/keycloak/ /opt/keycloak/
ENTRYPOINT ["/opt/keycloak/bin/kc.sh"]
CMD ["start", "--optimized", "--import-realm"]
