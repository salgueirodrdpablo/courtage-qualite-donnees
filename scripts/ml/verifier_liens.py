"""
verifier_liens.py — Contrôle, APRÈS la saisie manuelle, des liens
personne ↔ entreprise marqués « lien » dans l'onglet liens_a_creer.
LECTURE SEULE : lit le fichier de revue et l'extraction du jour.

    python scripts/ml/verifier_liens.py reports/fusions/fusions_<h>.xlsx

À lancer après un pipeline COMPLET (l'extraction doit contenir les liens
saisis). Pour chaque lien attendu, vérifie les deux sens de la convention :
    principal = personne,   secondaire = entreprise,  relation « Pro »
    principal = entreprise, secondaire = personne,    relation « Privé »

Console : comptages seulement (aucun nom). Le détail des liens incomplets
(Id seulement) est écrit dans reports/imports/verif_liens_<h>.csv.
"""

import argparse
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(RACINE / "scripts"))

PRO, PRIVE = "Pro", "Privé"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("revue", help="fichier fusions_<h>.xlsx, onglet liens_a_creer jugé")
    args = ap.parse_args()

    import config
    conn = sqlite3.connect(RACINE / config.DB)
    r = pd.read_excel(args.revue, sheet_name="liens_a_creer", dtype=str)
    col = [c for c in r.columns if c.startswith("verdict")][0]
    attendus = r[r[col].fillna("").str.strip().str.lower().str.startswith("lien")]
    ap_ = pd.read_sql("""SELECT Primary_Account__c AS a, Secondary_Account__c AS b,
                                Main_Relation__c AS rel
                         FROM staging_accountpartner
                         WHERE Primary_Account__c IS NOT NULL
                           AND Secondary_Account__c IS NOT NULL""", conn)
    conn.close()
    sens = {(a, b): rel for a, b, rel in zip(ap_["a"], ap_["b"], ap_["rel"])}
    nb = ap_.groupby(["a", "b"]).size().to_dict()

    lignes = []
    for _, l in attendus.iterrows():
        p, e = l["personne_Id"], l["entreprise_Id"]
        pro, prive = sens.get((p, e)), sens.get((e, p))
        if pro is None and prive is None:
            etat = "absent"
        elif pro is None or prive is None:
            etat = "un seul sens"
        elif pro != PRO or prive != PRIVE:
            etat = "relation à vérifier"
        elif nb.get((p, e), 0) > 1 or nb.get((e, p), 0) > 1:
            etat = "saisi en double"
        else:
            etat = "ok"
        lignes.append({"personne_Id": p, "entreprise_Id": e, "etat": etat,
                       "relation_personne_vers_entreprise": pro,
                       "relation_entreprise_vers_personne": prive})
    res = pd.DataFrame(lignes, columns=["personne_Id", "entreprise_Id", "etat",
                                        "relation_personne_vers_entreprise",
                                        "relation_entreprise_vers_personne"])

    print(f"Liens attendus : {len(res)}")
    print(res["etat"].value_counts().to_string() if len(res) else "  (aucun)")
    a_revoir = res[res["etat"] != "ok"]
    if len(a_revoir):
        dossier = RACINE / "reports" / "imports"
        dossier.mkdir(parents=True, exist_ok=True)
        sortie = dossier / f"verif_liens_{datetime.now():%Y%m%d_%H%M}.csv"
        a_revoir.to_csv(sortie, index=False, encoding="utf-8")
        print(f"\n{len(a_revoir)} lien(s) à reprendre (Id seulement) : {sortie}")
        return 1
    print("\n✔ Tous les liens sont présents dans les deux sens.")
    return 0


if __name__ == "__main__":
    sys.exit(main())