# scripts/creer_vues.py
"""Crée les vues métier et vérifie qu'elles sont réellement interrogeables.

Ce module ne contient AUCUNE liste de fichiers SQL : il délègue le
chargement à quality_checks.recreer_vues(), qui est propriétaire de
FICHIERS_VUES. Avoir eu deux listes de fichiers dans deux modules a coûté
cher — creer_vues.py ne chargeait que 00_vues.sql, donc un pipeline lancé
sur une base neuve ne créait jamais les vues de Q07, Q16 et Q17, sans
lever la moindre erreur.

Son apport propre est le contrôle : une vue peut se créer en référençant
une colonne inexistante, SQLite n'échoue qu'à l'interrogation. On
interroge donc chaque vue immédiatement après sa création.

À appeler après chaque chargement. Précision utile : une vue SQLite
SURVIT au DROP TABLE de charger() — elle redevient interrogeable dès que
la table est recréée. Ce qui la casse pour de bon, c'est la disparition
d'une COLONNE qu'elle utilise, ou une définition modifiée dans le .sql et
jamais rejouée.

Lancement :
    python scripts/creer_vues.py
"""

import sqlite3
import sys
from pathlib import Path

import config
import quality_checks

RACINE = Path(__file__).resolve().parent.parent


def creer(conn, verbeux=True):
    """Rejoue les fichiers SQL, puis interroge chaque vue créée.

    Renvoie False si au moins une vue est inutilisable, afin que
    l'appelant puisse échouer explicitement au lieu de le découvrir plus
    tard sous forme de règle NON ÉVALUÉE."""
    try:
        quality_checks.recreer_vues(conn)
    except sqlite3.Error as e:
        print(f"✖ Échec du chargement des fichiers SQL : {e}")
        return False

    vues = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='view' ORDER BY name")]
    vues_de_regles = {r["vue"] for r in quality_checks.REGLES}

    cassees = []
    for v in vues:
        try:
            # LIMIT 1 suffit à prouver que la vue compile et s'exécute.
            # Le COUNT(*) n'est fait qu'en mode bavard : sur les vues de
            # doublons, il coûte beaucoup plus cher qu'une validation.
            conn.execute(f"SELECT * FROM {v} LIMIT 1").fetchall()
            if verbeux:
                n = conn.execute(f"SELECT COUNT(*) FROM {v}").fetchone()[0]
                marque = "·" if v in vues_de_regles else " "
                print(f"  ✔{marque} {v:<38} {n:>7} lignes")
        except Exception as e:
            cassees.append(v)
            print(f"  ✖  {v:<38} {e}")

    # Une règle du référentiel sans vue du tout : le fichier SQL ne la
    # définit pas, ou son nom ne correspond pas à celui déclaré dans REGLES.
    absentes = sorted(vues_de_regles - set(vues))
    if absentes:
        print(f"  ✖  vues de règles absentes : {', '.join(absentes)}")

    if verbeux:
        print(f"\n  {len(vues)} vues, dont {len(vues_de_regles & set(vues))} "
              f"de règles sur {len(vues_de_regles)} attendues")
        print("  (· = vue adossée à une règle du référentiel)")

    return not cassees and not absentes


def main():
    conn = sqlite3.connect(RACINE / config.DB)
    print("Création des vues métier :")
    ok = creer(conn)
    conn.close()
    if not ok:
        print("\n⚠ Au moins une vue est inutilisable. Les règles concernées "
              "sortiront en NON ÉVALUÉE et l'historique qualité ne sera pas "
              "alimenté — c'est voulu.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())