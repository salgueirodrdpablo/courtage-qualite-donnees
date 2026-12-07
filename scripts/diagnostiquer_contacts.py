"""
diagnostiquer_contacts.py — Pourquoi des tâches TERMINÉES récentes ne
comptent-elles pas comme contact ? LECTURE SEULE.

    python scripts/diagnostiquer_contacts.py reports/affinage_probables_<h>.xlsx
    python scripts/diagnostiquer_contacts.py reports/affinage_probables_<h>.xlsx --onglet suivi_sans_contact

Pour les comptes de l'onglet (par défaut suivi_sans_contact), liste chaque
tâche fermée dont l'échéance OU la clôture date de moins de 24 mois, avec la
raison pour laquelle qualifier_comptes_actifs.py l'a écartée (ou non) :
  · sans date de clôture        CompletedDateTime vide
  · jour de clôture en masse    clôturée un jour écarté (connu ou détecté)
  · marqueur                    échéance 2090+
  · clôture ancienne            clôturée il y a plus de 24 mois
  · comptée                     devrait apparaître comme contact
Console : comptages seulement. Détail (Id seulement, pas de noms) :
reports/diagnostic_contacts_<h>.xlsx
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
from qualifier_comptes_actifs import (ANNEE_MARQUEUR, SEUIL_MINUTE,  # noqa: E402
                                      clotures_en_masse, jour, lire_activites, vrai)

MOIS = 24


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("affinage")
    ap.add_argument("--onglet", default="suivi_sans_contact")
    args = ap.parse_args()
    ids = set(pd.read_excel(args.affinage, sheet_name=args.onglet, dtype={"Id": str})["Id"])
    print(f"Comptes de l'onglet {args.onglet} : {len(ids)}")

    conn = sqlite3.connect(RACINE / config.DB)
    t = lire_activites(conn, "staging_task",
                       ["Id", "Status", "ActivityDate", "IsClosed", "CompletedDateTime"])
    conn.close()
    auj = pd.Timestamp(date.today())
    limite = auj - pd.DateOffset(months=MOIS)

    fini = t[vrai(t["IsClosed"])].copy()
    fini["terminee_le"] = jour(fini["CompletedDateTime"])
    fini["echeance"] = jour(fini["ActivityDate"])
    fini["en_masse"], _ = clotures_en_masse(fini)
    print(f"Clôtures en masse : jours de campagne connus + rafales de {SEUIL_MINUTE} tâches "
          f"ou plus fermées dans la même minute")

    x = fini[fini["AccountId"].isin(ids)
             & ((fini["echeance"] >= limite) | (fini["terminee_le"] >= limite))].copy()
    x["raison"] = "comptée"
    x.loc[x["terminee_le"] < limite, "raison"] = "clôture ancienne (> 24 mois)"
    x.loc[x["terminee_le"] > auj, "raison"] = "clôture dans le futur"
    x.loc[x["en_masse"], "raison"] = "clôture en masse"
    x.loc[x["terminee_le"].isna(), "raison"] = "sans date de clôture"
    x.loc[x["echeance"].dt.year >= ANNEE_MARQUEUR, "raison"] = "marqueur"

    print(f"\nTâches fermées récentes (échéance ou clôture < {MOIS} mois) sur ces comptes : "
          f"{len(x)}, sur {x['AccountId'].nunique()} comptes")
    r = x.groupby("raison").agg(taches=("Id", "size"), comptes=("AccountId", "nunique"))
    print(r.to_string())
    print("\nStatut des tâches concernées :")
    print(x["Status"].fillna("(vide)").value_counts().to_string())
    m = x[x["raison"] == "clôture en masse"]
    if len(m):
        print("\nJours de clôture en masse qui touchent ces comptes :")
        print(m["terminee_le"].dt.strftime("%Y-%m-%d").value_counts().head(10).to_string())

    sortie = RACINE / "reports" / f"diagnostic_contacts_{datetime.now():%Y%m%d_%H%M}.xlsx"
    out = x[["AccountId", "Id", "Status", "echeance", "terminee_le", "raison"]] \
        .sort_values(["raison", "AccountId"])
    for c in ["echeance", "terminee_le"]:
        out[c] = out[c].dt.date
    out.to_excel(sortie, index=False)
    print(f"\n→ {sortie}  (Id seulement)")
    return 0


if __name__ == "__main__":
    sys.exit(main())