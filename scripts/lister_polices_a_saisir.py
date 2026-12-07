"""
lister_polices_a_saisir.py — Q12 : parmi les comptes sans police (ni sur eux,
ni sur un compte lié), lesquels ont PROBABLEMENT une police qui n'a jamais été
saisie dans Salesforce ? LECTURE SEULE : lit courtage.db et l'Excel de
qualification. Rien n'est modifié.

    python scripts/lister_polices_a_saisir.py reports/qualification_actifs_<h>.xlsx

Population : la vue v_q12_comptes_sans_police (pipeline du jour).

Indices qu'une police existe hors Salesforce (colonnes 0/1 + date) :
  · dossier OneDrive du client (dossier_onedrive de la qualification)
  · suivi LAMal fait : une tâche terminée dont l'objet contient « LAMal »
    (on ne suit pas la LAMal de quelqu'un qui n'en a pas chez nous)
  · affaire signée : opportunité ou devis gagné (Signé, Accepted…)
  · contact réel depuis moins de 24 mois (tâche faite hors NR et clôtures en
    masse, rendez-vous, e-mail — colonnes de la qualification)

Catégorie (une seule, dans cet ordre) :
  1 Affaire signée sans police      opportunité / devis gagné → saisir la police
  2 Police hors Salesforce          contact < 24 mois ET (dossier OneDrive OU
                                    suivi LAMal) → le conseiller saisit la police
  3 Client suivi, police à confirmer contact < 24 mois, sans autre indice
                                    → demander au conseiller
  4 Prospect                        jamais d'affaire gagnée, opportunité / devis
                                    ouvert ou perdu → pas de police à saisir
  5 Sans indice                     rien de tout ça → question de STATUT
                                    (déjà traitée par le paquet « à statuer »)
  0 Non actif (hors chantier)       statut autre qu'Actif (Ne_pas_contacter —
                                    surtout des mineurs —, À l'étranger…) :
                                    prioritaire sur tout le reste

Produit reports/polices_a_saisir_<h>.xlsx (noms de clients : hors Git, jamais
transmis tel quel) : lisez_moi, synthese (catégorie × département), un onglet
par catégorie 1 à 3, triés par département puis conseiller.
Console : comptages seulement.
"""

import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402
from qualifier_comptes_actifs import (clotures_en_masse, jour, lire_activites,  # noqa: E402
                                      norm, sans_reponse, vrai)
from affiner_probables import issue  # noqa: E402

MOIS_CONTACT = 24
CONTACTS = ["tache_terminee", "rendez_vous", "email"]
CATEGORIES = [("Affaire signée sans police", "affaire_signee"),
              ("Police hors Salesforce", "police_hors_sf"),
              ("Client suivi, police à confirmer", "a_confirmer"),
              ("Prospect", None), ("Sans indice", None), ("Non actif (hors chantier)", None)]


def par_id(ids, serie):
    serie = serie[~serie.index.duplicated()]
    return pd.Series(serie.reindex(ids.to_numpy()).to_numpy(), index=ids.index)


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    x = pd.read_excel(sys.argv[1], sheet_name=None, dtype={"Id": str})
    garde = [df.dropna(axis=1, how="all") for df in x.values()
             if "Id" in df.columns and "classe" in df.columns and len(df)]
    q = pd.concat(garde, ignore_index=True).drop_duplicates("Id").set_index("Id")
    auj = pd.Timestamp(date.today())

    conn = sqlite3.connect(RACINE / config.DB)
    v = pd.read_sql("SELECT * FROM v_q12_comptes_sans_police", conn)
    col_id = "Id" if "Id" in v.columns else v.columns[0]
    q12 = pd.DataFrame({"Id": v[col_id].astype(str)}).drop_duplicates()
    a = pd.read_sql("SELECT Id, Name, Statut_du_Compte__c AS statut FROM staging_account",
                    conn).set_index("Id")
    t = lire_activites(conn, "staging_task", ["Id", "Subject", "IsClosed", "CompletedDateTime",
                                              "ActivityDate"])
    o = pd.read_sql("SELECT AccountId, StageName FROM staging_opportunity", conn)
    dv = pd.read_sql("SELECT AccountId, Status FROM staging_quote", conn)
    conn.close()
    ids = set(q12["Id"])
    print(f"Q12 (comptes sans police, ni sur eux ni sur un compte lié) : {len(q12)}")

    # ── Indices
    fini = t[vrai(t["IsClosed"]) & t["AccountId"].isin(ids)].copy()
    if len(fini):
        masse, _ = clotures_en_masse(fini)
        fini = fini[~masse & ~sans_reponse(fini)]
    lam = fini[fini["Subject"].map(norm).str.contains(r"\blamal\b", regex=True, na=False)]
    lam_d = jour(lam["CompletedDateTime"]).groupby(lam["AccountId"]).max()
    q12["suivi_lamal_fait"] = par_id(q12["Id"], lam_d)

    iss = pd.concat([o.assign(i=o["StageName"].map(issue))[["AccountId", "i"]],
                     dv.assign(i=dv["Status"].map(issue))[["AccountId", "i"]]])
    iss = iss[iss["AccountId"].isin(ids)]
    comptes_i = iss.groupby(["AccountId", "i"]).size().unstack(fill_value=0) \
        .reindex(columns=["gagne", "ouvert", "perdu"], fill_value=0)
    for k in ["gagne", "ouvert", "perdu"]:
        q12[f"affaires_{k}"] = par_id(q12["Id"], comptes_i[k]).fillna(0).astype(int)

    for k in ["Name", "statut"]:
        q12[k] = q12["Id"].map(a[k])
    for k in ["classe", "conseiller", "departement", "dossier_onedrive"] + CONTACTS:
        q12[k] = q12["Id"].map(q[k]) if k in q.columns else None
    for k in ["dossier_onedrive"] + CONTACTS:
        q12[k] = pd.to_datetime(q12[k], errors="coerce")
    q12["dernier_contact"] = q12[CONTACTS].max(axis=1)
    q12["mois_sans_contact"] = ((auj - q12["dernier_contact"]).dt.days / 30.44).round(1)
    recent = q12["mois_sans_contact"] <= MOIS_CONTACT
    onedrive = q12["dossier_onedrive"].notna()
    lamal = q12["suivi_lamal_fait"].notna()

    # ── Catégories (de la moins prioritaire à la plus prioritaire)
    q12["categorie"] = "Sans indice"
    q12.loc[(q12["affaires_ouvert"] + q12["affaires_perdu"]) > 0, "categorie"] = "Prospect"
    q12.loc[recent, "categorie"] = "Client suivi, police à confirmer"
    q12.loc[recent & (onedrive | lamal), "categorie"] = "Police hors Salesforce"
    q12.loc[q12["affaires_gagne"] > 0, "categorie"] = "Affaire signée sans police"
    # comptes non Actif (Ne_pas_contacter — surtout des mineurs —, À l'étranger…) :
    # pas de police à saisir dans le cadre de ce chantier
    q12.loc[q12["statut"].fillna("") != "Actif", "categorie"] = "Non actif (hors chantier)"
    q12["indices"] = (
        onedrive.map({True: "dossier OneDrive · ", False: ""})
        + lamal.map({True: "suivi LAMal fait · ", False: ""})
        + (q12["affaires_gagne"] > 0).map({True: "affaire signée · ", False: ""})
        + recent.map({True: "contact < 24 mois", False: ""})).str.rstrip(" ·")

    # ── Sorties
    ordre = [c for c, _ in CATEGORIES]
    synthese = pd.crosstab(q12["categorie"], q12["departement"].fillna("(vide)"),
                           margins=True, margins_name="TOTAL") \
        .reindex(ordre + ["TOTAL"]).fillna(0).astype(int)
    cols = ["Id", "Name", "departement", "conseiller", "statut", "classe", "categorie",
            "indices", "dernier_contact", "mois_sans_contact", "dossier_onedrive",
            "suivi_lamal_fait", "affaires_gagne", "affaires_ouvert", "affaires_perdu"]
    lisez = [l.rstrip() for l in __doc__[__doc__.index("Indices"):__doc__.index("Produit")]
             .splitlines()]
    sortie = RACINE / "reports" / f"polices_a_saisir_{datetime.now():%Y%m%d_%H%M}.xlsx"
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        pd.DataFrame({"Règles": lisez}).to_excel(w, sheet_name="lisez_moi", index=False)
        w.sheets["lisez_moi"].column_dimensions["A"].width = 95
        synthese.to_excel(w, sheet_name="synthese")
        for cat, onglet in CATEGORIES:
            if not onglet:
                continue
            df = q12.loc[q12["categorie"] == cat, cols] \
                .sort_values(["departement", "conseiller", "Name"], na_position="last").copy()
            for k in df.columns:
                if pd.api.types.is_datetime64_any_dtype(df[k]):
                    df[k] = df[k].dt.date
            df.to_excel(w, sheet_name=onglet, index=False)
            w.sheets[onglet].freeze_panes = "C2"
            w.sheets[onglet].auto_filter.ref = w.sheets[onglet].dimensions

    n = q12["categorie"].value_counts().reindex(ordre).fillna(0).astype(int)
    print("\nCatégorie :")
    print(n.to_string())
    print(f"\nPolices probablement à saisir (catégories 1 + 2) : {int(n.iloc[0] + n.iloc[1])} ; "
          f"à confirmer avec le conseiller (3) : {int(n.iloc[2])}")
    print(f"Indices : dossier OneDrive {int(onedrive.sum())}, suivi LAMal fait "
          f"{int(lamal.sum())}, affaire signée {int((q12['affaires_gagne'] > 0).sum())}, "
          f"contact < {MOIS_CONTACT} mois {int(recent.sum())}")
    print(f"Statut des comptes Q12 : " + ", ".join(
        f"{k} {v}" for k, v in q12["statut"].fillna("(vide)").value_counts().items()))
    print(f"\n→ {sortie}  (noms de clients : hors Git, jamais transmis tel quel)")
    print(f"Données du {date.today():%d.%m.%Y}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())