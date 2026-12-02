"""
AgriCoop Intelligence — chargeur des segments clients (ADLS Gold → PostgreSQL)

Write-back en mode « pull », comme charger_previsions.py.

Source : gold/exports/segment_client/<date_analyse>/segments.json
         Les clients y sont identifiés par client_jeton = HMAC-SHA256(clé, client_id).
Cible  : gold.segment_client (clé : coop_id, client_id, date_analyse), lue par la BI.

Ré-identification : Azure ne connaît pas la clé. Seul le plan opérationnel la détient
(AGRICOOP_CLE_PSEUDO, OCI Vault en production). Le chargeur recalcule le jeton de
chaque client de la coopérative et retrouve ainsi son client_id.

Garanties :
- Contrôle du contrat JSON avant toute écriture.
- Chaque jeton doit correspondre à un client connu, sinon rien n'est écrit
  (une clé différente de celle de l'export est détectée immédiatement).
- Une seule transaction : l'analyse de cette date est remplacée en entier, ou pas du tout.
- Idempotent : relancer le chargement donne le même résultat.

Utilisation, depuis la racine du dépôt :
    python data/pipelines/charger_segments.py                        # dernière analyse exportée
    python data/pipelines/charger_segments.py --date 2026-10-01
    python data/pipelines/charger_segments.py --fichier segments.json
    python data/pipelines/charger_segments.py --a-blanc
"""
import argparse
import hashlib
import hmac
import json
import os
import sys
import uuid
from datetime import date
from pathlib import Path

import psycopg2
from psycopg2.extras import execute_values

from charger_previsions import client_gold

DSN = os.getenv("AGRICOOP_DSN", "host=localhost port=5433 dbname=agricoop user=agricoop password=agricoop_dev")
PREFIXE = "exports/segment_client"
SEGMENTS_AUTORISES = {"Revendeurs", "Fidèles", "Récents", "À réactiver", "Occasionnels inactifs"}

DDL = """
CREATE SCHEMA IF NOT EXISTS gold;
CREATE TABLE IF NOT EXISTS gold.segment_client (
    coop_id        uuid    NOT NULL,
    client_id      uuid    NOT NULL,
    segment        text    NOT NULL,
    recence_j      integer NOT NULL,
    frequence      integer NOT NULL,
    montant_mad    numeric(12, 2) NOT NULL,
    panier_moyen   numeric(12, 2) NOT NULL,
    date_analyse   date    NOT NULL,
    version_modele text    NOT NULL,
    PRIMARY KEY (coop_id, client_id, date_analyse)
);
"""


def cle_pseudo():
    cle = os.getenv("AGRICOOP_CLE_PSEUDO", "")
    if len(cle) < 32:
        sys.exit("AGRICOOP_CLE_PSEUDO absente ou trop courte (32 caractères minimum).")
    return cle.encode()


def jeton(cle, valeur):
    # Même fonction que data/pipelines/pseudonymiseur.py
    return hmac.new(cle, str(valeur).encode(), hashlib.sha256).hexdigest()


def lire_depuis_adls(date_analyse):
    fs = client_gold()
    if not date_analyse:
        dates = [Path(p.name).name for p in fs.get_paths(path=PREFIXE, recursive=False) if p.is_directory]
        if not dates:
            sys.exit(f"Aucun export trouvé dans gold/{PREFIXE}.")
        date_analyse = max(dates)
    chemin = f"{PREFIXE}/{date_analyse}/segments.json"
    print(f"Source : gold/{chemin}")
    return json.loads(fs.get_file_client(chemin).download_file().readall())


def valider(payload):
    erreurs = []
    if payload.get("schema_version") != 1:
        erreurs.append(f"schema_version inattendue : {payload.get('schema_version')}")
    try:
        date.fromisoformat(payload["date_analyse"])
    except (KeyError, TypeError, ValueError):
        erreurs.append(f"date_analyse invalide : {payload.get('date_analyse')}")
    if not payload.get("version_modele"):
        erreurs.append("version_modele manquante")

    lignes = payload.get("segments") or []
    if not lignes:
        erreurs.append("aucun segment dans le fichier")

    vus = set()
    for i, s in enumerate(lignes):
        if "client_id" in s:
            erreurs.append(f"ligne {i} : identifiant brut présent, export refusé")
        try:
            uuid.UUID(s["coop_id"])
        except (KeyError, TypeError, ValueError):
            erreurs.append(f"ligne {i} : coop_id invalide")
        if s.get("segment") not in SEGMENTS_AUTORISES:
            erreurs.append(f"ligne {i} : segment inconnu ({s.get('segment')})")
        if not (isinstance(s.get("frequence"), int) and s["frequence"] >= 1):
            erreurs.append(f"ligne {i} : frequence invalide")
        if not (isinstance(s.get("recence_j"), int) and s["recence_j"] >= 1):
            erreurs.append(f"ligne {i} : recence_j invalide")
        if not (isinstance(s.get("montant_mad"), (int, float)) and s["montant_mad"] > 0):
            erreurs.append(f"ligne {i} : montant_mad invalide")
        cle = (s.get("coop_id"), s.get("client_jeton"))
        if cle in vus:
            erreurs.append(f"ligne {i} : doublon de client")
        vus.add(cle)
        if len(erreurs) > 20:
            break

    if erreurs:
        sys.exit("Contrat non respecté, rien n'est chargé :\n  - " + "\n  - ".join(erreurs))
    return lignes


def charger(payload, lignes, a_blanc):
    cle = cle_pseudo()
    date_analyse = payload["date_analyse"]
    version = payload["version_modele"]
    coops = sorted({s["coop_id"] for s in lignes})

    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        # Ré-identification : jeton -> client_id, uniquement pour les coopératives concernées
        cur.execute("SELECT coop_id::text, client_id::text FROM public.client WHERE coop_id::text = ANY(%s)",
                    (coops,))
        par_jeton = {(c, jeton(cle, cid)): cid for c, cid in cur.fetchall()}

        inconnus = [s["client_jeton"] for s in lignes if (s["coop_id"], s["client_jeton"]) not in par_jeton]
        if inconnus:
            sys.exit(f"{len(inconnus)} jeton(s) sans client correspondant, rien n'est chargé. "
                     "Cause probable : clé de pseudonymisation différente de celle de l'export.")

        valeurs = [(
            s["coop_id"], par_jeton[(s["coop_id"], s["client_jeton"])], s["segment"],
            s["recence_j"], s["frequence"], round(float(s["montant_mad"]), 2),
            round(float(s["panier_moyen"]), 2), date_analyse, version,
        ) for s in lignes]

        for instruction in DDL.split(";"):
            if instruction.strip():
                cur.execute(instruction)

        # Remplacer l'analyse de cette date, pour ces coopératives, en une seule transaction
        cur.execute("DELETE FROM gold.segment_client WHERE coop_id::text = ANY(%s) AND date_analyse = %s",
                    (coops, date_analyse))
        remplaces = cur.rowcount
        execute_values(cur, """
            INSERT INTO gold.segment_client
                (coop_id, client_id, segment, recence_j, frequence, montant_mad,
                 panier_moyen, date_analyse, version_modele)
            VALUES %s""", valeurs)

        cur.execute("""SELECT segment, count(*) FROM gold.segment_client
                       WHERE coop_id::text = ANY(%s) AND date_analyse = %s
                       GROUP BY 1 ORDER BY 2 DESC""", (coops, date_analyse))
        repartition = cur.fetchall()

        if a_blanc:
            conn.rollback()

    suffixe = " (simulation, rien d'écrit)" if a_blanc else ""
    print(f"Date d'analyse : {date_analyse} | modèle : {version}")
    print(f"Clients : {len(valeurs)} | lignes remplacées : {remplaces}{suffixe}")
    for segment, n in repartition:
        print(f"  {segment:<22} {n}")


def main():
    parser = argparse.ArgumentParser(description="Charge les segments clients Gold dans PostgreSQL.")
    parser.add_argument("--date", help="Date d'analyse exportée (AAAA-MM-JJ). Par défaut : la plus récente.")
    parser.add_argument("--fichier", help="Lire un segments.json local au lieu d'ADLS.")
    parser.add_argument("--a-blanc", action="store_true", help="Tout contrôler sans rien écrire.")
    args = parser.parse_args()

    if args.fichier:
        payload = json.loads(Path(args.fichier).read_text(encoding="utf-8"))
        print(f"Source : {args.fichier}")
    else:
        payload = lire_depuis_adls(args.date)

    charger(payload, valider(payload), args.a_blanc)


if __name__ == "__main__":
    main()
