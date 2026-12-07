"""
preparer_liens.py — Prépare l'IMPORT des liens personne ↔ entreprise
validés dans l'onglet liens_a_creer du fichier de preparer_fusions.py.
NE MODIFIE RIEN : produit des fichiers pour Data Loader (Insert sur
AccountPartner__c).

    python scripts/ml/preparer_liens.py reports/fusions/fusions_<h>.xlsx --attendu 31

--attendu : le nombre de liens marqués « lien » dans la revue. Si le
script en compte un autre, rien n'est produit.

Convention constatée le 09.11 dans les liens existants : chaque lien est
enregistré DEUX fois, une par sens.
    principal = personne,   secondaire = entreprise,  relation « Pro »
    principal = entreprise, secondaire = personne,    relation « Privé »
Name est un numéro automatique (AP-…) : il n'est pas fourni.

Refuse aussi si : une fiche n'existe plus, les types ne sont pas une
personne et une entreprise, ou le lien existe déjà (dans un sens ou
l'autre) dans l'extraction du jour.

Produit reports/imports/liens_<h>/ : lot1_1.csv (1 lien = 2 lignes),
lot2_10.csv, lot3_reste.csv.
Retour arrière : Data Loader écrit un fichier « success » avec l'Id de
chaque lien créé ; un Delete sur ces Id l'annule (suppression : avec
l'accord de la direction, comme toute suppression).
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "scripts"))

RELATION_VERS_ENTREPRISE = "Pro"
RELATION_VERS_PERSONNE = "Privé"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("revue", help="fichier fusions_<h>.xlsx, onglet liens_a_creer jugé")
    ap.add_argument("--attendu", type=int, required=True)
    ap.add_argument("--fictif", action="store_true")
    args = ap.parse_args()

    if args.fictif:
        chemin = RACINE / "data" / "fictif" / "courtage_fictif.db"
    else:
        import config
        chemin = RACINE / config.DB
    conn = sqlite3.connect(chemin)

    r = pd.read_excel(args.revue, sheet_name="liens_a_creer", dtype=str)
    col = [c for c in r.columns if c.startswith("verdict")][0]
    v = r[col].fillna("").str.strip().str.lower()
    liens = r[v.str.startswith("lien")].copy()
    non_juges = int((v == "").sum())
    # « fusion » : la personne est le doublon d'une fiche déjà liée à
    # l'entreprise — pas de lien, ce sont deux fiches à fusionner.
    a_fusionner = r[v.str.startswith("fusion")]

    comptes = pd.read_sql("SELECT Id, IsPersonAccount FROM staging_account", conn)
    est_personne = comptes.set_index("Id")["IsPersonAccount"].astype(str) \
        .str.lower().isin(["1", "true", "1.0"])
    reels = set(pd.read_sql("SELECT Id FROM v_compte_reel", conn)["Id"])
    existants = pd.read_sql("""SELECT Primary_Account__c AS a,
                                      Secondary_Account__c AS b
                               FROM staging_accountpartner
                            WHERE Primary_Account__c IS NOT NULL
                              AND Secondary_Account__c IS NOT NULL""", conn)
    deja = {tuple(sorted(x)) for x in zip(existants["a"], existants["b"])}
    conn.close()

    erreurs = []
    if non_juges:
        erreurs.append(f"{non_juges} ligne(s) sans verdict : juger toutes les "
                       f"lignes (lien / non)")
    if len(liens) != args.attendu:
        erreurs.append(f"{len(liens)} liens marqués « lien », vous en "
                       f"attendiez {args.attendu}")
    for _, l in liens.iterrows():
        p, e = l["personne_Id"], l["entreprise_Id"]
        if p not in reels or e not in reels:
            erreurs.append(f"{p} / {e} : une fiche n'est plus un compte réel")
        elif not est_personne.get(p, False) or est_personne.get(e, True):
            erreurs.append(f"{p} / {e} : pas une personne et une entreprise")
        elif tuple(sorted((p, e))) in deja:
            erreurs.append(f"{p} / {e} : lien déjà présent dans le CRM")
    if liens.duplicated(["personne_Id", "entreprise_Id"]).any():
        erreurs.append("lien en double dans la revue")

    print(f"Revue : {len(r)} propositions, {len(liens)} marquées « lien », "
          f"{len(a_fusionner)} « fusion »")
    if len(a_fusionner):
        print("  Les lignes « fusion » ne créent aucun lien. Elles vont dans "
              "la campagne de fusion : ajoutez la paire (personne proposée + "
              "sa fiche déjà liée) à l'onglet a_confirmer.")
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
            out.append({"Primary_Account__c": l["personne_Id"],
                        "Secondary_Account__c": l["entreprise_Id"],
                        "Main_Relation__c": RELATION_VERS_ENTREPRISE})
            out.append({"Primary_Account__c": l["entreprise_Id"],
                        "Secondary_Account__c": l["personne_Id"],
                        "Main_Relation__c": RELATION_VERS_PERSONNE})
        return pd.DataFrame(out, columns=["Primary_Account__c",
                                          "Secondary_Account__c",
                                          "Main_Relation__c"])

    liens = liens.reset_index(drop=True)
    lots = [("lot1_1", liens.iloc[:1]), ("lot2_10", liens.iloc[1:11]),
            ("lot3_reste", liens.iloc[11:])]
    dossier = RACINE / "reports" / "imports" / f"liens_{datetime.now():%Y%m%d_%H%M}"
    dossier.mkdir(parents=True, exist_ok=True)
    for nom, df in lots:
        sortie = dossier / f"{nom}.csv"
        lignes(df).to_csv(sortie, index=False, encoding="utf-8")
        print(f"À charger ({len(df):>3} liens = {2 * len(df):>3} lignes) : {sortie}")
    print("\nData Loader : Insert sur AccountPartner__c, mapping des 3 colonnes. "
          "GARDER les fichiers « success » : ils contiennent l'Id de chaque "
          "lien créé, seul moyen de les retirer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())