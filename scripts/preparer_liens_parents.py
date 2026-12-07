"""
preparer_liens_parents.py — Prépare l'IMPORT des liens enfant ↔ parent
jugés « lien » dans l'onglet liens_parents de mineurs_restants_<h>.xlsx.
NE MODIFIE RIEN : produit des fichiers pour Data Loader (Insert sur
AccountPartner__c).

    python scripts/preparer_liens_parents.py reports/mineurs_restants_<h>.xlsx --attendu 120

Convention (décision du 16.11) : chaque lien est saisi DEUX fois, la
relation donne le rôle du compte SECONDAIRE :
    principal = enfant,  secondaire = parent,  relation « Parent »
    principal = parent,  secondaire = enfant,  relation « Enfant »

Refuse de produire quoi que ce soit si : une ligne n'est pas jugée (hors
« déjà lié ») ; le nombre de « lien » diffère de --attendu ; un compte
n'est plus un compte personne réel ; le lien existe déjà dans un sens ou
l'autre ; une paire est en double ; les valeurs « Parent » ou « Enfant »
n'existent pas en base dans Main_Relation__c.

Produit reports/imports/liens_parents_<h>/ : lot1_1.csv (1 lien = 2
lignes), lot2_10.csv, lot3_reste.csv. Retour arrière : les fichiers
« success » de Data Loader portent l'Id de chaque lien créé (Delete, avec
l'accord de la direction).
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402

REL_VERS_PARENT = "Parent"     # principal = enfant, secondaire = parent
REL_VERS_ENFANT = "Enfant"     # principal = parent, secondaire = enfant


def vrai(serie):
    return serie.astype(str).str.strip().str.lower().isin(["1", "true", "1.0"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("revue")
    ap.add_argument("--attendu", type=int, required=True)
    args = ap.parse_args()

    r = pd.read_excel(args.revue, sheet_name="liens_parents", dtype=str)
    col = [c for c in r.columns if c.startswith("verdict")][0]
    v = r[col].fillna("").str.strip().str.lower()
    liens = r[v.str.startswith("lien")].copy()
    non_juges = int(((v == "")).sum())

    conn = sqlite3.connect(RACINE / config.DB)
    reels = set(pd.read_sql("SELECT Id FROM v_compte_reel", conn)["Id"])
    a = pd.read_sql("SELECT Id, IsPersonAccount FROM staging_account", conn)
    personne = set(a.loc[vrai(a["IsPersonAccount"]), "Id"])
    ex = pd.read_sql("""SELECT Primary_Account__c AS x, Secondary_Account__c AS y
                        FROM staging_accountpartner WHERE Primary_Account__c IS NOT NULL
                          AND Secondary_Account__c IS NOT NULL""", conn)
    valeurs = set(pd.read_sql("SELECT DISTINCT Main_Relation__c AS v "
                              "FROM staging_accountpartner", conn)["v"].dropna())
    conn.close()
    deja = {tuple(sorted(z)) for z in zip(ex["x"], ex["y"])}

    erreurs = []
    if non_juges:
        erreurs.append(f"{non_juges} ligne(s) sans verdict (lien / non)")
    if len(liens) != args.attendu:
        erreurs.append(f"{len(liens)} « lien », vous en attendiez {args.attendu}")
    for val in (REL_VERS_PARENT, REL_VERS_ENFANT):
        if val not in valeurs:
            erreurs.append(f"la relation « {val} » n'existe pas en base : nom exact à vérifier")
    if liens.duplicated(["enfant_Id", "parent_Id"]).any():
        erreurs.append("paire en double dans la revue")
    for _, l in liens.iterrows():
        e, pa = l["enfant_Id"], l["parent_Id"]
        if not {e, pa} <= reels or not {e, pa} <= personne:
            erreurs.append(f"{e} / {pa} : plus un compte personne réel")
        elif tuple(sorted((e, pa))) in deja:
            erreurs.append(f"{e} / {pa} : lien déjà présent dans le CRM")

    print(f"Revue : {len(r)} paires, {len(liens)} « lien », "
          f"{int(v.str.startswith('non').sum())} « non », "
          f"{int(v.str.startswith('déjà').sum())} déjà liées, {non_juges} non jugées")
    print(f"Enfants concernés : {liens['enfant_Id'].nunique()} ; "
          f"parents : {liens['parent_Id'].nunique()}")
    if erreurs:
        print("\n✖ RIEN N'EST PRODUIT :")
        for e in erreurs[:20]:
            print(f"  · {e}")
        if len(erreurs) > 20:
            print(f"  · … et {len(erreurs) - 20} autre(s)")
        return 1

    def lignes(df):
        out = []
        for _, l in df.iterrows():
            out.append({"Primary_Account__c": l["enfant_Id"],
                        "Secondary_Account__c": l["parent_Id"],
                        "Main_Relation__c": REL_VERS_PARENT})
            out.append({"Primary_Account__c": l["parent_Id"],
                        "Secondary_Account__c": l["enfant_Id"],
                        "Main_Relation__c": REL_VERS_ENFANT})
        return pd.DataFrame(out, columns=["Primary_Account__c", "Secondary_Account__c",
                                          "Main_Relation__c"])

    liens = liens.reset_index(drop=True)
    dossier = RACINE / "reports" / "imports" / f"liens_parents_{datetime.now():%Y%m%d_%H%M}"
    dossier.mkdir(parents=True, exist_ok=True)
    for nom, df in [("lot1_1", liens.iloc[:1]), ("lot2_10", liens.iloc[1:11]),
                    ("lot3_reste", liens.iloc[11:])]:
        sortie = dossier / f"{nom}.csv"
        lignes(df).to_csv(sortie, index=False, encoding="utf-8")
        print(f"À charger ({len(df):>3} liens = {2 * len(df):>3} lignes) : {sortie}")
    print("\nData Loader : Insert sur AccountPartner__c, mapping des 3 colonnes. "
          "Après le lot 1, vérifier sur la fiche de l'enfant ET du parent que "
          "chaque sens affiche la bonne relation, et qu'aucun lien inverse "
          "n'a été créé automatiquement (sinon : charger une seule ligne par lien). "
          "GARDER les fichiers « success ».")
    return 0


if __name__ == "__main__":
    sys.exit(main())