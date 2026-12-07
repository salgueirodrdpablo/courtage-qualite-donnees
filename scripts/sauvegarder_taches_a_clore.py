"""
sauvegarder_taches_a_clore.py — Sauvegarde COMPLÈTE (tous les champs) des
tâches candidates à la clôture, lue dans Salesforce juste avant la
campagne. LECTURE SEULE : requêtes SOQL uniquement, aucune écriture.

    python scripts/sauvegarder_taches_a_clore.py --motifs relance appel disqualifie

Mêmes --motifs que preparer_cloture_taches.py. À lancer le jour même,
après le pipeline et AVANT tout chargement Data Loader.

Complète le fichier de retour arrière de preparer_cloture_taches.py
(Id + statut d'origine, suffisant pour annuler une clôture) : ici, tous
les champs, au cas où une automatisation modifierait autre chose que le
statut au moment de la clôture.

Produit backups/taches_a_clore_<horodatage>.csv — données personnelles
(objets, descriptions) : hors Git.
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import config

RACINE = Path(__file__).resolve().parent.parent
MOTIFS = {
    "relance": "Relance automatique redondante",
    "doublon": "Doublon",
    "appel": "Appel manqué de plus de 30 jours",
    "disqualifie": "Compte disqualifié",
}
TAILLE_PAQUET = 200          # Id par requête : reste loin de la limite SOQL
TYPES_EXCLUS = {"address", "location", "base64"}   # champs composés : non requêtables tels quels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--motifs", nargs="+", required=True, choices=sorted(MOTIFS))
    args = ap.parse_args()
    retenus = [MOTIFS[m] for m in args.motifs]

    conn = sqlite3.connect(RACINE / config.DB)
    f = pd.read_sql("SELECT tache_cle AS Id, motif_cloture, donnees_au "
                    "FROM fait_tache WHERE a_clore = 1", conn)
    conn.close()
    jour = date.today().isoformat()
    if set(f["donnees_au"].dropna()) != {jour}:
        print(f"✖ fait_tache n'est pas du jour ({jour}) : lancez le pipeline d'abord.")
        return 1
    ids = sorted(f.loc[f["motif_cloture"].isin(retenus), "Id"])
    print(f"Tâches à sauvegarder : {len(ids)} (motifs : {', '.join(args.motifs)})")
    if not ids:
        return 1

    from salesforce_connexion import connexion
    sf = connexion()
    champs = [c["name"] for c in sf.Task.describe()["fields"]
              if c["type"] not in TYPES_EXCLUS]
    lignes = []
    for k in range(0, len(ids), TAILLE_PAQUET):
        paquet = ids[k:k + TAILLE_PAQUET]
        liste = ", ".join(f"'{i}'" for i in paquet)
        r = sf.query_all(f"SELECT {', '.join(champs)} FROM Task WHERE Id IN ({liste})")
        for rec in r["records"]:
            rec.pop("attributes", None)
            lignes.append(rec)

    sauvegarde = pd.DataFrame(lignes, columns=champs)
    manquantes = set(ids) - set(sauvegarde["Id"])
    (RACINE / "backups").mkdir(exist_ok=True)
    sortie = RACINE / "backups" / f"taches_a_clore_{datetime.now():%Y%m%d_%H%M}.csv"
    sauvegarde.to_csv(sortie, index=False, encoding="utf-8")

    print(f"Sauvegardées : {len(sauvegarde)} tâches, {len(champs)} champs")
    if manquantes:
        print(f"⚠ {len(manquantes)} tâche(s) introuvable(s) dans Salesforce "
              f"(supprimées ou closes depuis le pipeline ?) : relancez le "
              f"pipeline avant de préparer la campagne.")
    print(f"→ {sortie}  (données personnelles : hors Git)")
    return 0 if not manquantes else 1


if __name__ == "__main__":
    sys.exit(main())