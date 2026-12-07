"""
preparer_campagne_mineurs.py — Prépare la campagne « mineurs » à partir de
l'onglet mineurs de reports/qualification_actifs_<h>.xlsx :
  1. Account : Statut_du_Compte__c → Ne_pas_contacter
  2. Task    : création d'une échéance-marqueur par mineur
               « Ne pas contacter - Enfant », 31.12.2099, Not Started,
               priorité Normal, attribuée à l'utilisateur PROPRIETAIRE
NE MODIFIE RIEN : produit des fichiers pour Data Loader.

    python scripts/preparer_campagne_mineurs.py reports/qualification_actifs_<h>.xlsx --attendu 629

Lignes retenues : toutes, sauf celles dont la colonne verdict commence par
« autre » ou « garder » (décision de revue). --attendu = nombre retenu.

Refuse de produire quoi que ce soit si :
  · le nombre retenu diffère de --attendu ;
  · un compte n'est plus Actif dans l'extraction du jour (statut changé
    depuis la revue), ou n'est plus mineur aujourd'hui, ou est décédé ;
  · la valeur Ne_pas_contacter, le statut Not Started, la priorité Normal
    n'existent pas tels quels en base, ou le propriétaire n'est pas un
    utilisateur actif.
Un mineur qui porte DÉJÀ un marqueur ouvert (échéance au 01.01.2090 ou
après, quel que soit l'objet : « Ne pas contacter », note…) ne reçoit PAS
de tâche 2099 : seuls ceux qui n'ont vraiment rien la reçoivent (règle du
16.11). Le statut est changé pour tous.

Produit :
  backups/rollback_mineurs_<h>.csv           Id + statut d'origine, AVANT chargement
  reports/imports/mineurs_<h>/comptes_lot1_1.csv, _lot2_10.csv, _lot3_reste.csv
      Update sur Account : Id, Statut_du_Compte__c
  reports/imports/mineurs_<h>/taches_lot1_1.csv, _lot2_10.csv, _lot3_reste.csv
      Insert sur Task : WhatId, OwnerId, Subject, ActivityDate, Status, Priority
Ordre : comptes (1 → 10 → reste), PUIS tâches (1 → 10 → reste).
Garder les fichiers « success » des tâches : ils portent l'Id de chaque
tâche créée, seul moyen de les retirer (Delete, accord de la direction).
"""

import argparse
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402

CHAMP = "Statut_du_Compte__c"
CIBLE = "Ne_pas_contacter"
PROPRIETAIRE = "005FAKE00000000010"
OBJET = "Ne pas contacter - Enfant"
ECHEANCE = "2099-12-31"
STATUT_TACHE = "Not Started"
PRIORITE = "Normal"
MAJORITE = 18


def vrai(serie):
    return serie.astype(str).str.strip().str.lower().isin(["1", "true", "1.0"])


def lots(df):
    df = df.reset_index(drop=True)
    return [("lot1_1", df.iloc[:1]), ("lot2_10", df.iloc[1:11]), ("lot3_reste", df.iloc[11:])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("revue", help="qualification_actifs_<h>.xlsx")
    ap.add_argument("--attendu", type=int, required=True)
    args = ap.parse_args()

    r = pd.read_excel(args.revue, sheet_name="mineurs", dtype=str)
    col = [c for c in r.columns if c.lower().startswith("verdict")]
    v = r[col[0]].fillna("").str.strip().str.lower() if col else pd.Series("", index=r.index)
    ecartes = v.str.startswith(("autre", "garder"))
    retenus = r[~ecartes].copy()

    conn = sqlite3.connect(RACINE / config.DB)
    a = pd.read_sql(f"SELECT Id, {CHAMP} AS statut, PersonBirthdate, Decede__pc "
                    "FROM staging_account", conn).set_index("Id")
    existe = lambda sql, val: conn.execute(sql, (val,)).fetchone()[0] > 0  # noqa: E731
    ok_cible = existe(f"SELECT COUNT(*) FROM staging_account WHERE {CHAMP} = ?", CIBLE)
    ok_statut = existe("SELECT COUNT(*) FROM staging_task WHERE Status = ?", STATUT_TACHE)
    ok_prio = existe("SELECT COUNT(*) FROM staging_task WHERE Priority = ?", PRIORITE)
    ok_owner = existe("SELECT COUNT(*) FROM staging_user WHERE Id = ? "
                      "AND IsActive IN (1, 'true', 'True', '1')", PROPRIETAIRE)
    deja = set(pd.read_sql(
        "SELECT AccountId FROM staging_task WHERE substr(ActivityDate, 1, 4) >= '2090' "
        "AND IsClosed IN (0, 'false', 'False', '0')", conn)["AccountId"])
    conn.close()

    auj = pd.Timestamp(date.today())
    naiss = pd.to_datetime(retenus["Id"].map(a["PersonBirthdate"]).astype(str).str[:10],
                           format="%Y-%m-%d", errors="coerce")
    age = (auj - naiss).dt.days / 365.25
    plus_actif = retenus["Id"].map(a[ "statut"]) != "Actif"
    plus_mineur = ~(age < MAJORITE)
    decede = vrai(retenus["Id"].map(a["Decede__pc"]).fillna("0"))

    print(f"Revue : {len(r)} mineurs, {int(ecartes.sum())} écartés par verdict, "
          f"{len(retenus)} retenus")
    print(f"  plus Actifs depuis la revue : {int(plus_actif.sum())}")
    print(f"  plus mineurs aujourd'hui    : {int(plus_mineur.sum())}")
    print(f"  décédés                     : {int(decede.sum())}")
    print(f"  ont déjà un marqueur 2090+ ouvert : "
          f"{int(retenus['Id'].isin(deja).sum())} (statut changé, pas de tâche 2099)")
    print(f"  recevront la tâche « {OBJET} » : "
          f"{int((~retenus['Id'].isin(deja)).sum())}")

    erreurs = []
    if len(retenus) != args.attendu:
        erreurs.append(f"{len(retenus)} retenus, vous en attendiez {args.attendu}")
    if (plus_actif | plus_mineur | decede).any():
        erreurs.append("des comptes ne sont plus Actifs, plus mineurs ou décédés : "
                       "relancer qualifier_comptes_actifs.py et refaire la revue")
    if retenus["Id"].duplicated().any():
        erreurs.append("Id en double dans la revue")
    for ok, quoi in [(ok_cible, f"la valeur {CIBLE}"), (ok_statut, f"le statut {STATUT_TACHE}"),
                     (ok_prio, f"la priorité {PRIORITE}")]:
        if not ok:
            erreurs.append(f"{quoi} n'existe pas en base : nom exact à vérifier")
    if not ok_owner:
        erreurs.append(f"le propriétaire {PROPRIETAIRE} n'est pas un utilisateur actif")
    if erreurs:
        print("\n✖ RIEN N'EST PRODUIT :")
        for e in erreurs:
            print(f"  · {e}")
        return 1

    h = f"{datetime.now():%Y%m%d_%H%M}"
    (RACINE / "backups").mkdir(exist_ok=True)
    rollback = RACINE / "backups" / f"rollback_mineurs_{h}.csv"
    retenus[["Id"]].assign(**{CHAMP: retenus["Id"].map(a["statut"])}).to_csv(
        rollback, index=False, encoding="utf-8")

    dossier = RACINE / "reports" / "imports" / f"mineurs_{h}"
    dossier.mkdir(parents=True, exist_ok=True)
    comptes = retenus[["Id"]].assign(**{CHAMP: CIBLE})
    taches = pd.DataFrame({"WhatId": retenus.loc[~retenus["Id"].isin(deja), "Id"],
                           "OwnerId": PROPRIETAIRE, "Subject": OBJET,
                           "ActivityDate": ECHEANCE, "Status": STATUT_TACHE,
                           "Priority": PRIORITE})
    print()
    for prefixe, df in [("comptes", comptes), ("taches", taches)]:
        for nom, part in lots(df):
            sortie = dossier / f"{prefixe}_{nom}.csv"
            part.to_csv(sortie, index=False, encoding="utf-8")
            print(f"{prefixe:<8} {len(part):>4} lignes : {sortie}")
    print(f"\nRetour arrière des statuts ({len(comptes)} comptes, écrit avant "
          f"chargement) : {rollback}")
    print("\nData Loader, dans cet ordre :")
    print("  1. Update sur Account (Id, Statut_du_Compte__c) : lots 1 → 10 → reste")
    print("  2. Insert sur Task (WhatId, OwnerId, Subject, ActivityDate, Status, "
          "Priority) : lots 1 → 10 → reste")
    print("  GARDER les fichiers « success » des tâches (Id créés).")
    print(f"Données du {date.today():%d.%m.%Y}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())