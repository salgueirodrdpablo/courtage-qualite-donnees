"""
Contrôle de complétude : comptages Salesforce vs SQLite.

Utilisable en direct ou appelé par run_pipeline.py via verifier().
Un écart de volume invalide tout ce qui suit dans le pipeline : c'est
une étape bloquante.
"""

import sqlite3
import sys

import pandas as pd

from config import DB
from extract_salesforce import OBJETS
from load import nom_table


def verifier(sf, conn, verbeux=True):
    """Compare les volumes Salesforce et SQLite, objet par objet.
    Retourne (tout_ok, DataFrame)."""
    lignes = []
    for objet in OBJETS:
        table = nom_table(objet)
        try:
            total_sf = sf.query(f"SELECT COUNT() FROM {objet}")["totalSize"]
            total_db = int(pd.read_sql(
                f"SELECT COUNT(*) AS n FROM {table}", conn)["n"][0])
            lignes.append({"objet": objet, "salesforce": total_sf,
                           "sqlite": total_db, "ecart": total_sf - total_db,
                           "erreur": ""})
        except Exception as e:
            lignes.append({"objet": objet, "salesforce": None, "sqlite": None,
                           "ecart": None, "erreur": str(e)})

    df = pd.DataFrame(lignes)
    tout_ok = bool((df["ecart"] == 0).all() and (df["erreur"] == "").all())

    if verbeux:
        print(f"\n{'Objet':<20} {'Salesforce':>12} {'SQLite':>12}   Statut")
        print("-" * 62)
        for _, r in df.iterrows():
            if r["erreur"]:
                statut = f"ERREUR : {r['erreur'][:30]}"
                sf_txt = db_txt = "—"
            else:
                statut = "OK" if r["ecart"] == 0 else f"ÉCART ({r['ecart']:+d})"
                sf_txt, db_txt = f"{r['salesforce']}", f"{r['sqlite']}"
            print(f"{r['objet']:<20} {sf_txt:>12} {db_txt:>12}   {statut}")
        print("-" * 62)
        print("Chargement complet et fiable" if tout_ok
              else "Écarts détectés — à investiguer avant de continuer")

    return tout_ok, df


def main():
    from salesforce_connexion import connexion
    sf = connexion()
    conn = sqlite3.connect(DB)
    tout_ok, _ = verifier(sf, conn)
    conn.close()
    return 0 if tout_ok else 1


if __name__ == "__main__":
    sys.exit(main())