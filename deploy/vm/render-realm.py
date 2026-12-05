#!/usr/bin/env python3
"""Render the production realm from the dev realm (apps/keycloak/realm-agricoop.json, unchanged).

    python3 render-realm.py <dev realm> <output> <DOMAIN>

- agricoop-web / agricoop-backoffice: redirect URIs, web origins and post-logout URIs point at
  https://shop.<DOMAIN> / https://app.<DOMAIN> instead of localhost:5173 / 5174;
- agricoop-dev-cli is dropped: a public client with the password grant is for local scripts only;
- ${KC_*} placeholders stay: Keycloak substitutes them from its environment at import.

Fails if a localhost URL is left, so a new one in the dev realm is noticed at deploy time.
"""

import json
import re
import sys

DEV_ONLY_CLIENTS = {"agricoop-dev-cli"}


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    src, dst, domain = sys.argv[1:]
    public = {
        "agricoop-web": f"https://shop.{domain}",
        "agricoop-backoffice": f"https://app.{domain}",
    }

    with open(src, encoding="utf-8") as f:
        realm = json.load(f)

    clients = []
    for client in realm["clients"]:
        client_id = client["clientId"]
        if client_id in DEV_ONLY_CLIENTS:
            continue
        if client_id in public:
            base = public[client_id]
            client["redirectUris"] = [f"{base}/*"]
            client["webOrigins"] = [base]
            client.setdefault("attributes", {})["post.logout.redirect.uris"] = f"{base}/*"
        clients.append(client)
    realm["clients"] = clients

    text = json.dumps(realm, ensure_ascii=False, indent=2)
    leftover = sorted(set(re.findall(r"https?://(?:localhost|127\.0\.0\.1)[^\s\"]*", text)))
    if leftover:
        sys.exit(f"render-realm: localhost URLs left in the realm {leftover}; extend render-realm.py.")
    missing = set(public) - {c["clientId"] for c in clients}
    if missing:
        sys.exit(f"render-realm: clients not found in the dev realm: {sorted(missing)}")

    with open(dst, "w", encoding="utf-8", newline="\n") as f:
        f.write(text + "\n")
    print(f"render-realm: {dst} (shop.{domain}, app.{domain})")


if __name__ == "__main__":
    main()
