"""
AgriCoop Intelligence — chargeur des alertes QR (ADLS Gold → PostgreSQL)

Write-back en mode « pull », comme charger_previsions.py et charger_segments.py.

Source : gold/exports/alerte_qr/<date_analyse>/alertes.json
Cible  : gold.alerte_qr (clé : coop_id, qr_id, date_analyse), lue par le backoffice et la BI.

Les QR identifient des produits, pas des personnes : pas de ré-identification ici.
Le chargeur ne modifie JAMAIS qr_code.statut : désactiver un QR reste une décision
du gestionnaire de la coopérative, prise dans le backoffice.

Garanties :
- Contrôle du contrat JSON avant toute écriture ; la vérité terrain (est_copie) est refusée.
- Chaque qr_id doit être un QR d'unité connu de la coopérative, sinon rien n'est écrit.
- Une seule transaction : l'analyse de cette date est remplacée en entier, ou pas du tout.
- Idempotent.

Utilisation, depuis la racine du dépôt :
    python data/pipelines/charger_alertes_qr.py                       # dernière analyse exportée
    python data/pipelines/charger_alertes_qr.py --date 2026-09-30
    python data/pipelines/charger_alertes_qr.py --fichier alertes.json
    python data/pipelines/charger_alertes_qr.py --a-blanc
"""
import argparse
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
PREFIXE = "exports/alerte_qr"
NIVEAUX = {"signalé", "à vérifier"}
INTERDITS = {"est_copie", "score_iso", "client_id", "client_jeton"}

DDL = """
CREATE SCHEMA IF NOT EXISTS gold;
CREATE TABLE IF NOT EXISTS gold.alerte_qr (
    coop_id          uuid    NOT NULL,
    qr_id            uuid    NOT NULL,
    niveau           text    NOT NULL CHECK (niveau IN ('signalé', 'à vérifier')),
    nb_scans         integer NOT NULL,
    nb_villes        integer NOT NULL,
    distance_max_km  numeric(8, 1) NOT NULL,
    duree_jours      numeric(8, 1) NOT NULL,
    date_analyse     date    NOT NULL,
    regle            text    NOT NULL,
    PRIMARY KEY (coop_id, qr_id, date_analyse)
);
"""


def lire_depuis_adls(date_analyse):
    fs = client_gold()
    if not date_analyse:
        dates = [Path(p.name).name for p in fs.get_paths(path=PREFIXE, recursive=False) if p.is_directory]
        if not dates:
            sys.exit(f"Aucun export trouvé dans gold/{PREFIXE}.")
        date_analyse = max(dates)
    chemin = f"{PREFIXE}/{date_analyse}/alertes.json"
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

    lignes = payload.get("alertes")
    if lignes is None:
        erreurs.append("champ « alertes » absent")
        lignes = []

    vus = set()
    for i, a in enumerate(lignes):
        if INTERDITS & a.keys():
            erreurs.append(f"ligne {i} : champ interdit {sorted(INTERDITS & a.keys())}")
        for champ in ("coop_id", "qr_id"):
            try:
                uuid.UUID(a[champ])
            except (KeyError, TypeError, ValueError):
                erreurs.append(f"ligne {i} : {champ} invalide")
        if a.get("niveau") not in NIVEAUX:
            erreurs.append(f"ligne {i} : niveau inconnu ({a.get('niveau')})")
        if not (isinstance(a.get("nb_villes"), int) and a["nb_villes"] >= 2):
            erreurs.append(f"ligne {i} : nb_villes invalide pour une alerte")
        if not (isinstance(a.get("nb_scans"), int) and a["nb_scans"] >= a.get("nb_villes", 0)):
            erreurs.append(f"ligne {i} : nb_scans invalide")
        if not a.get("regle"):
            erreurs.append(f"ligne {i} : regle manquante")
        cle = (a.get("coop_id"), a.get("qr_id"))
        if cle in vus:
            erreurs.append(f"ligne {i} : doublon de QR")
        vus.add(cle)
        if len(erreurs) > 20:
            break

    if erreurs:
        sys.exit("Contrat non respecté, rien n'est chargé :\n  - " + "\n  - ".join(erreurs))
    return lignes


def charger(payload, lignes, a_blanc):
    date_analyse = payload["date_analyse"]
    coops = sorted({a["coop_id"] for a in lignes})

    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        if lignes:
            cur.execute("""SELECT coop_id::text, qr_id::text FROM public.qr_code
                           WHERE niveau = 'unite' AND coop_id::text = ANY(%s)""", (coops,))
            connus = set(cur.fetchall())
            inconnus = [a["qr_id"] for a in lignes if (a["coop_id"], a["qr_id"]) not in connus]
            if inconnus:
                sys.exit(f"{len(inconnus)} QR inconnu(s) ou non unitaire(s), rien n'est chargé "
                         f"(exemple : {inconnus[0]}).")

        for instruction in DDL.split(";"):
            if instruction.strip():
                cur.execute(instruction)

        cur.execute("DELETE FROM gold.alerte_qr WHERE coop_id::text = ANY(%s) AND date_analyse = %s",
                    (coops, date_analyse))
        remplaces = cur.rowcount
        if lignes:
            execute_values(cur, """
                INSERT INTO gold.alerte_qr
                    (coop_id, qr_id, niveau, nb_scans, nb_villes, distance_max_km,
                     duree_jours, date_analyse, regle)
                VALUES %s""", [(
                    a["coop_id"], a["qr_id"], a["niveau"], a["nb_scans"], a["nb_villes"],
                    round(float(a["distance_max_km"]), 1), round(float(a["duree_jours"]), 1),
                    date_analyse, a["regle"],
                ) for a in lignes])

        cur.execute("""SELECT niveau, count(*) FROM gold.alerte_qr
                       WHERE coop_id::text = ANY(%s) AND date_analyse = %s
                       GROUP BY 1 ORDER BY 1""", (coops, date_analyse))
        repartition = cur.fetchall()

        if a_blanc:
            conn.rollback()

    suffixe = " (simulation, rien d'écrit)" if a_blanc else ""
    print(f"Date d'analyse : {date_analyse}")
    print(f"Alertes : {len(lignes)} | lignes remplacées : {remplaces}{suffixe}")
    for niveau, n in repartition:
        print(f"  {niveau:<12} {n}")


def main():
    parser = argparse.ArgumentParser(description="Charge les alertes QR Gold dans PostgreSQL.")
    parser.add_argument("--date", help="Date d'analyse exportée (AAAA-MM-JJ). Par défaut : la plus récente.")
    parser.add_argument("--fichier", help="Lire un alertes.json local au lieu d'ADLS.")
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
