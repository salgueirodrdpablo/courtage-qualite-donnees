"""
revue_cloture.py — VUE de contrôle des tâches candidates à la clôture,
avant toute validation. Lecture seule : lit fait_tache (pipeline du
jour), écrit un fichier Excel de revue.

    python scripts/revue_cloture.py

Produit reports/revue_cloture_<h>.xlsx (objets de tâches et noms de
clients : hors Git, jamais transmis) :
  synthese        par motif : à clore, en retard, marqueurs 2090 écartés
  un onglet par motif, une ligne par tâche, avec ce qui justifie le motif :
      doublon           la tâche GARDÉE (Id, objet, échéance)
      relance           l'autre suivi ouvert qui la rend redondante
      appel manqué      le retard
      disqualifié       le statut du compte
  colonne verdict à remplir pendant la revue (ok / garder).

Les tâches datées en 2090 ou après sont des MARQUEURS volontaires
(décision du 09.11) : jamais candidates, comptées à part. Les notes non
plus (décision du 11.11 : échéances volontaires, normales).
"""

import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402

COLONNES_FLAGS = [("compte_disqualifie", "Compte disqualifié"),
                  ("relance_redondante", "Relance automatique redondante"),
                  ("appel_manque_ancien", "Appel manqué de plus de 30 jours"),
                  ("doublon", "Doublon")]
ONGLETS = {"Doublon": "doublons",
           "Relance automatique redondante": "relances",
           "Appel manqué de plus de 30 jours": "appels_manques",
           "Compte disqualifié": "disqualifies"}


def main():
    conn = sqlite3.connect(RACINE / config.DB)
    f = pd.read_sql("SELECT * FROM fait_tache", conn)
    jour = datetime.now().strftime("%Y-%m-%d")
    if set(f["donnees_au"].dropna()) != {jour}:
        print(f"⚠ fait_tache date du {', '.join(sorted(set(f['donnees_au'].dropna())))}, "
              f"pas d'aujourd'hui : relancez le pipeline pour une vue à jour.")
    if "marqueur" not in f.columns:
        print("✖ fait_tache n'a pas de colonne marqueur : remplacez "
              "build_etoile.py et relancez le pipeline.")
        return 1
    clients = pd.read_sql("SELECT client_cle, nom, statut, courtier FROM dim_client",
                          conn).set_index("client_cle")
    users = pd.read_sql("SELECT Id, Name FROM staging_user", conn) \
        .set_index("Id")["Name"] if "staging_user" in {
            r[0] for r in conn.execute("SELECT name FROM sqlite_master")} else pd.Series(dtype=str)
    conn.close()

    f["client"] = f["client_cle"].map(clients["nom"])
    f["statut_compte"] = f["client_cle"].map(clients["statut"])
    f["conseiller"] = f["client_cle"].map(clients["courtier"])
    f["cree_par"] = f["creee_par"].map(users).fillna(f["creee_par"])
    # Une tâche sans échéance a une case vide : en texte vide, pour que
    # les tris et les min/max ne mélangent pas texte et valeur manquante.
    f["echeance"] = f["echeance"].fillna("")

    # ── Synthèse
    lignes = []
    for col, lib in COLONNES_FLAGS:
        a = f[f["motif_cloture"] == lib]
        lignes.append({"motif": lib, "a_clore": len(a),
                       "dont_en_retard": int(a["en_retard"].sum()),
                       "marqueurs_2090_ecartes": int(((f[col] == 1)
                                                      & (f["marqueur"] == 1)).sum()),
                       "echeance_min": a.loc[a["echeance"] != "", "echeance"].min(),
                       "echeance_max": a.loc[a["echeance"] != "", "echeance"].max()})
    synthese = pd.DataFrame(lignes)
    synthese.loc[len(synthese)] = {"motif": "TOTAL",
                                   "a_clore": int(synthese["a_clore"].sum()),
                                   "dont_en_retard": int(synthese["dont_en_retard"].sum()),
                                   "marqueurs_2090_ecartes": int(f["marqueur"].sum()),
                                   "echeance_min": "", "echeance_max": ""}

    base = ["tache_cle", "objet", "client", "statut_compte", "conseiller",
            "echeance", "retard_jours", "date_creation", "cree_par"]
    onglets = {}

    # Doublons : la tâche gardée, désignée par build_etoile (doublon_de) —
    # même règle que le calcul, y compris pour les contrôles back-office
    # (doublon seulement sur la même police, le même devis ou la même
    # opportunité).
    if "doublon_de" not in f.columns:
        print("✖ fait_tache n'a pas de colonne doublon_de : remplacez "
              "build_etoile.py et relancez le pipeline.")
        return 1
    d = f[f["motif_cloture"] == "Doublon"]
    gardees = f[["tache_cle", "objet", "echeance"]].rename(
        columns={"tache_cle": "tache_gardee", "objet": "objet_garde",
                 "echeance": "echeance_gardee"})
    onglets["doublons"] = d.merge(gardees, left_on="doublon_de",
                                  right_on="tache_gardee", how="left")[
        base + ["categorie", "lien", "tache_gardee", "objet_garde",
                "echeance_gardee"]]

    # Relances : l'autre suivi ouvert le plus proche
    r = f[f["motif_cloture"] == "Relance automatique redondante"]
    autres = f[(f["categorie"] != "Relance automatique") & (f["marqueur"] == 0)
               & f["tache_cle"].isin(set(f["tache_cle"]) - set(r["tache_cle"]))] \
        .sort_values("echeance")
    prochain = autres.groupby("client_cle").agg(
        autres_suivis_ouverts=("tache_cle", "size"),
        prochain_suivi=("objet", "first"),
        echeance_prochain_suivi=("echeance", "first")).reset_index()
    onglets["relances"] = r.merge(prochain, on="client_cle", how="left")[
        base + ["autres_suivis_ouverts", "prochain_suivi", "echeance_prochain_suivi"]]

    for lib in ["Appel manqué de plus de 30 jours", "Compte disqualifié"]:
        onglets[ONGLETS[lib]] = f[f["motif_cloture"] == lib][base]

    for k in onglets:
        onglets[k] = onglets[k].sort_values(["conseiller", "client", "echeance"]) \
            .assign(**{"verdict (ok / garder)": ""})

    sortie = RACINE / "reports" / f"revue_cloture_{datetime.now():%Y%m%d_%H%M}.xlsx"
    sortie.parent.mkdir(exist_ok=True)
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        synthese.to_excel(w, sheet_name="synthese", index=False)
        for k, df in onglets.items():
            df.to_excel(w, sheet_name=k, index=False)
            w.sheets[k].freeze_panes = "A2"
            w.sheets[k].auto_filter.ref = w.sheets[k].dimensions

    # ── Console : comptages seulement
    print(synthese.to_string(index=False))
    dd = onglets["doublons"]
    print(f"\nDoublons sans tâche gardée retrouvée : {int(dd['tache_gardee'].isna().sum())}")
    rr = onglets["relances"]
    print(f"Relances sans autre suivi retrouvé : {int(rr['autres_suivis_ouverts'].isna().sum())}")
    print(f"\n→ {sortie}  (objets et noms de clients : hors Git)")
    return 0


if __name__ == "__main__":
    sys.exit(main())