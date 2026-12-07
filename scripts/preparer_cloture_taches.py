"""
preparer_cloture_taches.py — Prépare la CLÔTURE des tâches candidates
(fait_tache.a_clore = 1). NE MODIFIE RIEN, ni dans Salesforce ni dans la
base.

On clôt (Status = Completed), on ne supprime pas : l'historique reste
visible dans Salesforce, et le retour arrière est un simple Update.

    python scripts/preparer_cloture_taches.py --motifs relance doublon --attendu 1742

--motifs : les motifs VALIDÉS par la direction, et eux seuls. Un motif
non cité n'est pas chargé, même si ses tâches sont candidates.
    relance      Relance automatique redondante
    doublon      Doublon
    appel        Appel manqué de plus de 30 jours
    disqualifie  Compte disqualifié

--attendu : le nombre total de tâches que vous vous attendez à clore
pour ces motifs. Si le modèle en compte un autre, rien n'est produit :
on ne clôt pas un nombre qu'on n'a pas lu.

Le script refuse aussi de produire quoi que ce soit si :
  · fait_tache n'a pas été construit aujourd'hui (le retard et les
    doublons dépendent du jour) ;
  · fait_tache ne correspond plus à v_tache_ouverte (pipeline relancé
    sans reconstruire le modèle) ;
  · une candidate n'est plus ouverte dans l'extraction.

Garde-fou métier : clore des tâches peut laisser un client SANS aucune
échéance ouverte. Le script compte ces clients (Q18 attendu après
campagne) et les liste : ils devront recevoir une vraie échéance.

Produit, dans reports/imports/cloture_<horodatage>/ :
    lot1_1.csv, lot2_10.csv (un exemple par motif), lot3_reste.csv
    clients_sans_echeance_apres.csv
Et dans backups/ :
    rollback_cloture_<horodatage>.csv   Id + Status d'origine, lu dans
                                        staging_task, AVANT tout chargement

Data Loader : Update sur Task, mapping Id et Status uniquement.
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

import config

RACINE = Path(__file__).resolve().parent.parent
STATUT_CLOS = "Completed"

MOTIFS = {
    "relance": "Relance automatique redondante",
    "doublon": "Doublon",
    "appel": "Appel manqué de plus de 30 jours",
    "disqualifie": "Compte disqualifié",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--motifs", nargs="+", required=True,
                    choices=sorted(MOTIFS), help="motifs validés")
    ap.add_argument("--attendu", type=int, required=True,
                    help="nombre total de tâches à clore attendu")
    args = ap.parse_args()
    retenus = {MOTIFS[m] for m in args.motifs}

    conn = sqlite3.connect(RACINE / config.DB)
    presents = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    if not {"fait_tache", "v_tache_ouverte", "v_compte_perimetre_suivi"} <= presents:
        print("✖ fait_tache, v_tache_ouverte ou v_compte_perimetre_suivi "
              "absente — lancez le pipeline.")
        return 1

    f = pd.read_sql("""
        SELECT tache_cle AS Id, client_cle, motif_cloture, a_clore,
               donnees_au, en_retard
        FROM fait_tache
    """, conn)
    ouvertes = pd.read_sql(
        "SELECT Id, AccountId, Status, ActivityDate FROM v_tache_ouverte", conn)
    suivis = set(pd.read_sql(
        "SELECT Id FROM v_compte_perimetre_suivi", conn)["Id"])
    conn.close()

    erreurs = []
    jour = date.today().isoformat()
    if set(f["donnees_au"].dropna()) != {jour}:
        erreurs.append(f"fait_tache construit le "
                       f"{', '.join(sorted(set(f['donnees_au'].dropna())))}, "
                       f"pas aujourd'hui ({jour}) : relancez le pipeline")
    if len(f) != len(ouvertes) or set(f["Id"]) != set(ouvertes["Id"]):
        erreurs.append("fait_tache ne correspond plus à v_tache_ouverte : "
                       "relancez build_etoile.py")

    cand = f[(f["a_clore"] == 1) & f["motif_cloture"].isin(retenus)]
    plus_ouvertes = ~cand["Id"].isin(set(ouvertes["Id"]))
    if plus_ouvertes.any():
        erreurs.append(f"{int(plus_ouvertes.sum())} candidate(s) ne sont "
                       f"plus ouvertes dans l'extraction")
    if cand["Id"].duplicated().any():
        erreurs.append("Id en double")
    if len(cand) != args.attendu:
        erreurs.append(f"le modèle compte {len(cand)} tâches pour ces motifs, "
                       f"vous en attendiez {args.attendu}")

    print(f"Tâches ouvertes : {len(ouvertes)} — candidates retenues : "
          f"{len(cand)} (motifs : {', '.join(args.motifs)})")
    for m, n in cand["motif_cloture"].value_counts().items():
        print(f"    {m:<46} {n:>6}")
    exclus = f[(f["a_clore"] == 1) & ~f["motif_cloture"].isin(retenus)]
    if len(exclus):
        print(f"    (non retenues, motif non validé : {len(exclus)})")

    if erreurs:
        print("\n✖ RIEN N'EST PRODUIT :")
        for e in erreurs:
            print(f"  · {e}")
        return 1

    # ── Garde-fou : clients suivis qui n'auraient plus aucune échéance
    # Même règle que Q18 depuis le 09.11 : une tâche datée en 2090 ou après
    # est un marqueur, pas une échéance.
    reelles = ouvertes[ouvertes["ActivityDate"].isna()
                       | (ouvertes["ActivityDate"].astype(str).str[:4] < "2090")]
    restantes = reelles[~reelles["Id"].isin(set(cand["Id"]))]
    avec_echeance_apres = set(restantes["AccountId"].dropna())
    avec_echeance_avant = set(reelles["AccountId"].dropna())
    perdus = sorted((avec_echeance_avant - avec_echeance_apres) & suivis)
    q18_avant = len(suivis - avec_echeance_avant)
    print(f"\nQ18 avant : {q18_avant} — après campagne : "
          f"{q18_avant + len(perdus)} (+{len(perdus)} clients suivis qui "
          f"n'auraient plus aucune échéance)")

    # ── Lots : 1, puis un exemple par motif (jusqu'à 10), puis le reste
    cand = cand.sort_values(["motif_cloture", "Id"]).reset_index(drop=True)
    lot1 = cand.head(1)
    reste = cand.iloc[1:]
    lot2 = reste.groupby("motif_cloture", sort=False).head(2).head(10)
    if len(lot2) < 10:
        lot2 = pd.concat([lot2, reste[~reste["Id"].isin(lot2["Id"])]
                         .head(10 - len(lot2))])
    lot3 = reste[~reste["Id"].isin(lot2["Id"])]
    assert len(lot1) + len(lot2) + len(lot3) == len(cand)

    horodatage = f"{datetime.now():%Y%m%d_%H%M}"
    dossier = RACINE / "reports" / "imports" / f"cloture_{horodatage}"
    dossier.mkdir(parents=True, exist_ok=True)
    (RACINE / "backups").mkdir(exist_ok=True)

    rollback = RACINE / "backups" / f"rollback_cloture_{horodatage}.csv"
    cand[["Id"]].merge(ouvertes[["Id", "Status"]], on="Id").to_csv(
        rollback, index=False, encoding="utf-8")

    fichiers = []
    for nom, l in [("lot1_1", lot1), ("lot2_10", lot2), ("lot3_reste", lot3)]:
        sortie = dossier / f"{nom}.csv"
        l[["Id"]].assign(Status=STATUT_CLOS).to_csv(
            sortie, index=False, encoding="utf-8")
        fichiers.append((sortie, len(l)))
    pd.DataFrame({"Id": perdus}).to_csv(
        dossier / "clients_sans_echeance_apres.csv", index=False,
        encoding="utf-8")

    print(f"\nRetour arrière ({len(cand)} lignes) : {rollback}")
    for sortie, n in fichiers:
        print(f"À charger ({n:>5} lignes)     : {sortie}")
    print(f"Clients à reprogrammer ({len(perdus)}) : "
          f"{dossier / 'clients_sans_echeance_apres.csv'}")
    print("\nData Loader : Update sur Task, mapping Id → Id et Status → Status.")
    return 0


if __name__ == "__main__":
    sys.exit(main())