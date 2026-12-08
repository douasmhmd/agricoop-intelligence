"""
AgriCoop Intelligence — envoi du bronze local vers ADLS (OCI → Azure)

Le pseudonymiseur écrit les événements déjà pseudonymisés dans
data/lake/bronze/date=AAAA-MM-JJ/evenements.jsonl. Ce script envoie ces fichiers dans
le container « bronze » d'ADLS, où le Job Databricks les lit.

Seuls des événements pseudonymisés quittent OCI : la clé HMAC reste sur la VM
(loi 09-08). Le script refuse d'envoyer un fichier qui contient un événement non
pseudonymisé ou un champ personnel.

Par défaut, seuls les jours TERMINÉS sont envoyés (le fichier du jour est encore en
cours d'écriture). Chaque fichier envoyé est noté dans un manifeste local avec son
empreinte SHA-256 : un fichier inchangé n'est jamais renvoyé, un fichier modifié l'est.

Accès Azure : service principal dédié « sp-agricoop-oci-bronze », rôle
Storage Blob Data Contributor sur le container bronze UNIQUEMENT. Il ne peut ni lire
gold, ni lancer Databricks. Variables :
    AZURE_TENANT_ID, AGRICOOP_BRONZE_CLIENT_ID, AGRICOOP_BRONZE_CLIENT_SECRET

Utilisation, depuis la racine du dépôt :
    python data/pipelines/envoyer_bronze.py --a-blanc            # liste ce qui partirait
    python data/pipelines/envoyer_bronze.py                      # jours terminés
    python data/pipelines/envoyer_bronze.py --inclure-aujourdhui # démo : envoie aussi le jour en cours
"""
import argparse
import hashlib
import json
import os
import sys
from datetime import date
from pathlib import Path

RACINE = Path(__file__).resolve().parents[2]
BRONZE = Path(os.getenv("AGRICOOP_BRONZE", RACINE / "data" / "lake" / "bronze"))
MANIFESTE = BRONZE / ".envois.json"
COMPTE = os.getenv("AGRICOOP_ADLS_ACCOUNT", "stagricoopdata26")
CONTAINER = "bronze"
PREFIXE = "evenements"
CHAMPS_INTERDITS = {"nom", "telephone", "email", "adresse", "client_id", "token", "jeton"}


def empreinte(chemin):
    return hashlib.sha256(chemin.read_bytes()).hexdigest()


def cles_imbriquees(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield k
            yield from cles_imbriquees(v)
    elif isinstance(obj, list):
        for v in obj:
            yield from cles_imbriquees(v)


def controler(chemin):
    """Dernière barrière avant la sortie d'OCI : tout doit être pseudonymisé."""
    n = 0
    with open(chemin, encoding="utf-8") as f:
        for i, ligne in enumerate(f, 1):
            if not ligne.strip():
                continue
            evt = json.loads(ligne)
            if evt.get("pseudonymise") is not True:
                sys.exit(f"{chemin} ligne {i} : événement non pseudonymisé, rien n'est envoyé.")
            interdits = CHAMPS_INTERDITS & set(cles_imbriquees(evt))
            if interdits:
                sys.exit(f"{chemin} ligne {i} : champ interdit {sorted(interdits)}, rien n'est envoyé.")
            n += 1
    return n


def a_envoyer(inclure_aujourdhui):
    deja = json.loads(MANIFESTE.read_text(encoding="utf-8")) if MANIFESTE.exists() else {}
    aujourdhui = date.today().isoformat()
    fichiers = []
    for dossier in sorted(BRONZE.glob("date=*")):
        jour = dossier.name.removeprefix("date=")
        fichier = dossier / "evenements.jsonl"
        if not fichier.exists() or (jour >= aujourdhui and not inclure_aujourdhui):
            continue
        h = empreinte(fichier)
        if deja.get(str(fichier.relative_to(BRONZE))) != h:
            fichiers.append((fichier, jour, h))
    return fichiers, deja


def client_bronze():
    variables = ("AZURE_TENANT_ID", "AGRICOOP_BRONZE_CLIENT_ID", "AGRICOOP_BRONZE_CLIENT_SECRET")
    manquantes = [v for v in variables if not os.getenv(v)]
    if manquantes:
        sys.exit(f"Variables manquantes : {', '.join(manquantes)} (service principal sp-agricoop-oci-bronze).")
    from azure.identity import ClientSecretCredential
    from azure.storage.filedatalake import DataLakeServiceClient

    cred = ClientSecretCredential(os.environ["AZURE_TENANT_ID"], os.environ["AGRICOOP_BRONZE_CLIENT_ID"],
                                  os.environ["AGRICOOP_BRONZE_CLIENT_SECRET"])
    return DataLakeServiceClient(f"https://{COMPTE}.dfs.core.windows.net", credential=cred) \
        .get_file_system_client(CONTAINER)


def main():
    parser = argparse.ArgumentParser(description="Envoie le bronze pseudonymisé vers ADLS.")
    parser.add_argument("--a-blanc", action="store_true", help="contrôle et liste, sans rien envoyer")
    parser.add_argument("--inclure-aujourdhui", action="store_true", help="envoie aussi le jour en cours")
    args = parser.parse_args()

    if not BRONZE.exists():
        sys.exit(f"Dossier bronze introuvable : {BRONZE}")
    fichiers, deja = a_envoyer(args.inclure_aujourdhui)
    if not fichiers:
        print("Rien de nouveau à envoyer.")
        return

    total = 0
    for fichier, jour, _ in fichiers:
        total += controler(fichier)
    print(f"{len(fichiers)} fichier(s), {total} événement(s) pseudonymisé(s) contrôlé(s)")

    if args.a_blanc:
        for fichier, jour, _ in fichiers:
            print(f"  à envoyer : {fichier.relative_to(BRONZE)} → {CONTAINER}/{PREFIXE}/date={jour}/evenements.jsonl")
        print("Mode à blanc : rien n'est envoyé.")
        return

    fs = client_bronze()
    for fichier, jour, h in fichiers:
        cible = f"{PREFIXE}/date={jour}/evenements.jsonl"
        with open(fichier, "rb") as f:
            fs.get_file_client(cible).upload_data(f, overwrite=True)
        deja[str(fichier.relative_to(BRONZE))] = h
        MANIFESTE.write_text(json.dumps(deja, indent=2), encoding="utf-8")   # après chaque envoi réussi
        print(f"  envoyé : {cible}")
    print("Envoi terminé.")


if __name__ == "__main__":
    main()
