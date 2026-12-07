"""
generer_historique.py — Historique SIMULÉ des règles qualité, pour la base fictive.

La base fictive n'a qu'un jour : la courbe « Santé des données » n'aurait
qu'un point. Ce module ajoute à fait_qualite une dizaine de mesures
antérieures, qui suivent le déroulé réel du stage (sans ses chiffres) :

    J-54  baseline            tout est haut
    J-47  définitions finales Q07 baisse (comptes liés exclus)
    J-46  campagnes           Q17 et Q05 tombent, Q16 baisse
    J-41  partants            Q16 baisse encore
    J-35  dédoublonnage       Q07 baisse (règle e-mail partagé) ; Q08 repasse sous son seuil
    J-28  clôture de tâches   Q18 monte (marqueurs exclus)
    J-21  mineurs             Q18 baisse
    J-14  fusions             Q07, Q01, Q12 baissent
    J-7   relances retirées   Q18 remonte (faux suivis supprimés)
    J-4   familles, LAMal     Q18 baisse
    J0    mesure du jour      (réelle, sur la base fictive)

Chaque point simulé porte « historique simulé (données fictives) » dans
Commentaire. Rejouer remplace les points simulés, ne les duplique jamais.
Appelé par run_pipeline.py --fictif, après l'historisation du jour.
"""

import re
from datetime import datetime, timedelta

import pandas as pd

MARQUE = "historique simulé (données fictives)"
JOURS = [-54, -47, -46, -41, -35, -28, -21, -14, -7, -4]

# Multiplicateur appliqué à la mesure du jour, point par point (même ordre
# que JOURS). Règle absente : stable à ±3 %.
TRAJECTOIRES = {
    # Q01 et Q09 en alerte au départ : le score part bas et remonte
    "Q01": [3.2, 3.1, 3.1, 3.0, 2.8, 2.5, 2.2, 1.3, 1.1, 1.0],
    "Q09": [9.0, 9.0, 8.5, 8.0, 6.0, 4.0, 2.5, 1.5, 1.2, 1.0],
    "Q02": [1.40, 1.15, 1.15, 1.12, 1.10, 1.08, 1.06, 1.04, 1.02, 1.01],
    "Q05": [6.0, 6.2, 1.0, 1.0, 1.05, 1.05, 1.1, 1.0, 1.0, 1.0],
    "Q07": [4.0, 2.1, 2.1, 2.1, 1.6, 1.6, 1.6, 1.0, 1.0, 1.0],
    "Q08": [2.0, 2.0, 1.9, 1.8, 1.6, 1.5, 1.4, 1.2, 1.1, 1.0],
    "Q12": [1.10, 1.06, 1.12, 1.12, 1.11, 1.11, 1.10, 1.02, 1.01, 1.00],
    "Q16": [3.7, 3.7, 2.2, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
    "Q17": [55.0, 55.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0, 1.0],
    "Q18": [0.95, 0.95, 0.95, 0.90, 0.90, 1.05, 0.75, 0.73, 1.20, 1.03],
}


def _verdict(seuil, anomalies, pct):
    m = re.search(r"([\d.]+)", str(seuil))
    if not m:
        return "OK"
    limite = float(m.group(1))
    valeur = pct if "%" in str(seuil) else anomalies
    return "ALERTE" if valeur > limite else "OK"


def completer(conn, synthese, horodatage, graine=7):
    """Ajoute à fait_qualite les points simulés antérieurs à `horodatage`."""
    import random
    r = random.Random(graine)
    if conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'fait_qualite'").fetchone():
        conn.execute("DELETE FROM fait_qualite WHERE Commentaire = ?", (MARQUE,))
    jour = synthese[synthese["Verdict"] != "NON ÉVALUÉE"].copy()
    points = []
    for i, decalage in enumerate(JOURS):
        quand = horodatage + timedelta(days=decalage)
        quand = quand.replace(hour=9, minute=r.randint(0, 59))
        for _, ligne in jour.iterrows():
            traj = TRAJECTOIRES.get(ligne["Règle"])
            k = traj[i] if traj else 1 + r.uniform(-0.03, 0.03) + 0.002 * -decalage
            n = int(round(float(ligne["Anomalies"]) * k))
            pop = ligne["Population"]
            pct = round(100 * n / pop, 2) if pop else None
            p = ligne.to_dict()
            p.update({"Anomalies": n, "% population": pct,
                      "Verdict": _verdict(ligne["Seuil"], n, pct),
                      "Commentaire": MARQUE, "execution": quand.strftime("%Y-%m-%d %H:%M")})
            points.append(p)
    pd.DataFrame(points).to_sql("fait_qualite", conn, if_exists="append", index=False)
    conn.commit()
    return len(JOURS)


if __name__ == "__main__":
    import sqlite3
    import sys
    from pathlib import Path
    racine = Path(__file__).resolve().parents[2]
    sys.path.insert(0, str(racine / "scripts"))
    from config import DB
    conn = sqlite3.connect(racine / DB)
    dernier = pd.read_sql("SELECT * FROM fait_qualite WHERE COALESCE(Commentaire, '') <> ? "
                          "AND execution = (SELECT MAX(execution) FROM fait_qualite "
                          "WHERE COALESCE(Commentaire, '') <> ?)", conn, params=[MARQUE, MARQUE])
    n = completer(conn, dernier, datetime.strptime(dernier["execution"].iloc[0], "%Y-%m-%d %H:%M"))
    print(f"{n} points simulés ajoutés avant la mesure du {dernier['execution'].iloc[0]}")