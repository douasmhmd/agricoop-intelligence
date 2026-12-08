"""
AgriCoop Intelligence — chargeur des prévisions (ADLS Gold → PostgreSQL)

Write-back en mode « pull » : c'est le plan opérationnel qui va chercher les
prévisions exportées par Databricks. Azure n'a jamais d'accès en écriture à la
base opérationnelle.

Source : gold/exports/prevision_produit/<semaine>/previsions.json
Cible  : public.prevision_produit (clé : coop_id, produit_id, semaine, type_prevision)

Garanties :
- Contrôle du contrat JSON avant toute écriture (schema_version, champs, valeurs).
- Chaque code_produit doit exister pour la coopérative, sinon rien n'est écrit.
- Une seule transaction : tout est chargé ou rien ne l'est.
- Idempotent : relancer le chargement met à jour les mêmes lignes (UPSERT).

Accès ADLS, deux modes (lecture seule dans les deux cas) :
- poste de développement : jeton SAS (droits r + l) dans AGRICOOP_GOLD_SAS ;
- VM OCI (cron) : service principal Entra « sp-agricoop-oci », rôle Storage Blob Data Reader
  sur le container gold uniquement, via AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET.
Les secrets ne sont jamais écrits dans le dépôt (fichier protégé sur la VM, OCI Vault en production).

Utilisation, depuis la racine du dépôt :
    python data/pipelines/charger_previsions.py                          # dernière semaine exportée
    python data/pipelines/charger_previsions.py --semaine 2026-09-28
    python data/pipelines/charger_previsions.py --fichier previsions.json # test hors ligne
    python data/pipelines/charger_previsions.py --a-blanc                # contrôle sans écrire
"""
import argparse
import json
import os
import sys
import uuid
from datetime import date
from pathlib import Path

import psycopg2

DSN = os.getenv("AGRICOOP_DSN", "host=localhost port=5433 dbname=agricoop user=agricoop password=agricoop_dev")
COMPTE = os.getenv("AGRICOOP_ADLS_ACCOUNT", "stagricoopdata26")
CONTAINER = "gold"
PREFIXE = "exports/prevision_produit"
TYPES_AUTORISES = {"simulation_apres_historique", "operationnelle"}


def client_gold():
    from azure.storage.filedatalake import DataLakeServiceClient

    url = f"https://{COMPTE}.dfs.core.windows.net"
    sas = os.getenv("AGRICOOP_GOLD_SAS")
    if sas:
        sas = sas.strip().lstrip("?")
        if "sig=" not in sas or "sp=" not in sas:
            sys.exit("AGRICOOP_GOLD_SAS ne ressemble pas à un jeton SAS (il doit contenir sp= et sig=). "
                     "Copie le champ « Blob SAS token » du portail Azure.")
        credential = sas
    elif all(os.getenv(v) for v in ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET")):
        from azure.identity import ClientSecretCredential
        credential = ClientSecretCredential(os.environ["AZURE_TENANT_ID"], os.environ["AZURE_CLIENT_ID"],
                                            os.environ["AZURE_CLIENT_SECRET"])
    else:
        sys.exit("Aucun accès ADLS : définis AGRICOOP_GOLD_SAS (poste local) ou "
                 "AZURE_TENANT_ID, AZURE_CLIENT_ID et AZURE_CLIENT_SECRET (service principal).")
    return DataLakeServiceClient(url, credential=credential).get_file_system_client(CONTAINER)


def derniere_semaine(fs):
    semaines = [
        Path(p.name).name
        for p in fs.get_paths(path=PREFIXE, recursive=False)
        if p.is_directory
    ]
    if not semaines:
        sys.exit(f"Aucun export trouvé dans {CONTAINER}/{PREFIXE}.")
    return max(semaines)


def lire_depuis_adls(semaine):
    fs = client_gold()
    semaine = semaine or derniere_semaine(fs)
    chemin = f"{PREFIXE}/{semaine}/previsions.json"
    contenu = fs.get_file_client(chemin).download_file().readall()
    print(f"Source : abfss://{CONTAINER}@{COMPTE}.dfs.core.windows.net/{chemin}")
    return json.loads(contenu)


def valider(payload):
    erreurs = []
    if payload.get("schema_version") != 1:
        erreurs.append(f"schema_version inattendue : {payload.get('schema_version')}")
    if payload.get("type_prevision") not in TYPES_AUTORISES:
        erreurs.append(f"type_prevision inconnu : {payload.get('type_prevision')}")
    try:
        date.fromisoformat(payload["semaine"])
    except (KeyError, TypeError, ValueError):
        erreurs.append(f"semaine invalide : {payload.get('semaine')}")

    lignes = payload.get("previsions") or []
    if not lignes:
        erreurs.append("aucune prévision dans le fichier")

    vus = set()
    for i, p in enumerate(lignes):
        try:
            uuid.UUID(p["coop_id"])
        except (KeyError, TypeError, ValueError):
            erreurs.append(f"ligne {i} : coop_id invalide")
        q = p.get("quantite_prevue")
        if not isinstance(q, (int, float)) or q < 0:
            erreurs.append(f"ligne {i} : quantite_prevue invalide ({q})")
        if not p.get("code_produit") or not p.get("version_modele"):
            erreurs.append(f"ligne {i} : code_produit ou version_modele manquant")
        cle = (p.get("coop_id"), p.get("code_produit"))
        if cle in vus:
            erreurs.append(f"ligne {i} : doublon {cle}")
        vus.add(cle)

    if erreurs:
        sys.exit("Contrat non respecté, rien n'est chargé :\n  - " + "\n  - ".join(erreurs))
    return lignes


UPSERT = """
INSERT INTO public.prevision_produit
    (coop_id, produit_id, semaine, type_prevision, quantite_prevue, version_modele, date_calcul)
VALUES (%s, %s, %s, %s, %s, %s, now())
ON CONFLICT (coop_id, produit_id, semaine, type_prevision) DO UPDATE
SET quantite_prevue = EXCLUDED.quantite_prevue,
    version_modele  = EXCLUDED.version_modele,
    date_calcul     = now()
RETURNING (xmax = 0) AS insere
"""


def charger(payload, lignes, a_blanc):
    semaine = payload["semaine"]
    type_prev = payload["type_prevision"]

    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        # Correspondance code_produit -> produit_id, par coopérative
        coops = {p["coop_id"] for p in lignes}
        cur.execute(
            "SELECT coop_id::text, code, produit_id FROM public.produit WHERE coop_id::text = ANY(%s)",
            (list(coops),),
        )
        produits = {(c, code): pid for c, code, pid in cur.fetchall()}

        inconnus = sorted(
            {(p["coop_id"], p["code_produit"]) for p in lignes} - produits.keys()
        )
        if inconnus:
            sys.exit(f"Produits inconnus en base, rien n'est chargé : {inconnus}")

        inseres = maj = 0
        for p in lignes:
            cur.execute(UPSERT, (
                p["coop_id"],
                produits[(p["coop_id"], p["code_produit"])],
                semaine,
                type_prev,
                round(float(p["quantite_prevue"]), 2),
                p["version_modele"],
            ))
            if cur.fetchone()[0]:
                inseres += 1
            else:
                maj += 1

        if a_blanc:
            conn.rollback()
            print("Mode à blanc : contrôles OK, transaction annulée.")
        # sinon : commit automatique en sortie du bloc « with »

    print(f"Semaine : {semaine} | type : {type_prev}")
    suffixe = " (simulation, rien d'écrit)" if a_blanc else ""
    print(f"Prévisions : {len(lignes)} | insérées : {inseres} | mises à jour : {maj}{suffixe}")


def main():
    parser = argparse.ArgumentParser(description="Charge les prévisions Gold dans PostgreSQL.")
    parser.add_argument("--semaine", help="Semaine exportée (AAAA-MM-JJ). Par défaut : la plus récente.")
    parser.add_argument("--fichier", help="Lire un previsions.json local au lieu d'ADLS.")
    parser.add_argument("--a-blanc", action="store_true", help="Tout contrôler sans rien écrire.")
    args = parser.parse_args()

    if args.fichier:
        payload = json.loads(Path(args.fichier).read_text(encoding="utf-8"))
        print(f"Source : {args.fichier}")
    else:
        payload = lire_depuis_adls(args.semaine)

    lignes = valider(payload)
    charger(payload, lignes, args.a_blanc)


if __name__ == "__main__":
    main()
