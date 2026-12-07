"""
planifier_suivis.py — Transforme la liste « à traiter » en CALENDRIER :
chaque client actif en retard ou sans suivi reçoit une prochaine échéance
datée, étalée selon sa priorité et la capacité d'appel par jour.
NE MODIFIE RIEN : produit des fichiers pour Data Loader.

    python scripts/planifier_suivis.py reports/suivi_clients_<h>.xlsx
        → plan + charge par semaine (rien pour Data Loader)
    python scripts/planifier_suivis.py reports/suivi_clients_<h>.xlsx \\
        --attendu creer=1964 redater=1580
        → fichiers Data Loader (nombres affichés par le 1er passage)

Options : --capacite 40 (contacts par jour ouvré) · --debut 2026-12-07
(premier jour du calendrier, défaut : prochain jour ouvré) ·
--proprietaire <Id> (défaut : la téléphoniste 005FAKE00000000010).

Règles :
  · Ordre : P1, puis P2, puis P3 ; dans chaque priorité, score décroissant,
    puis dernier contact le plus ancien d'abord. On remplit les jours ouvrés
    (lundi-vendredi, hors fériés de FERIES) à hauteur de --capacite.
  · Sans suivi → nouvelle tâche « Suivi Général » (Not Started ; priorité
    High pour P1, Normal sinon ; description = priorité et motifs, aucune
    donnée client), propriétaire --proprietaire.
  · En retard → la tâche en retard la plus récente (ou celle de la famille)
    est REDATÉE à la date du plan. Une tâche partagée par plusieurs clients
    d'une même famille n'est redatée qu'une fois (date la plus proche). Les
    AUTRES tâches en retard du client sont listées (onglet
    retards_secondaires) pour décision, jamais modifiées.
  · Couverts par la famille, planifiés, consignes « ne pas contacter » : rien.

Refuse de produire les fichiers si : les nombres diffèrent de --attendu ;
une tâche à redater n'est plus ouverte ou plus en retard dans l'extraction
du jour ; un compte n'est plus Actif ; le propriétaire n'est pas actif ;
le fichier de suivi n'est pas du jour.

Produit :
  reports/plan_suivis_<h>.xlsx      plan (une ligne par client), charge par
                                    semaine × priorité × département,
                                    retards_secondaires, lisez_moi
  avec --attendu :
  backups/rollback_redatage_<h>.csv  Id + ActivityDate d'origine, AVANT chargement
  reports/imports/plan_suivis_<h>/redater_lot1_1.csv, _lot2_10, _lot3_reste
      Update sur Task : Id, ActivityDate
  reports/imports/plan_suivis_<h>/creer_lot1_1.csv, …
      Insert sur Task : WhatId, OwnerId, Subject, ActivityDate, Status,
      Priority, Description
RÈGLE DU PROJET : campagne en masse → validation de la direction ; lots
1 → 10 → reste ; garder les fichiers « success » (Id des tâches créées).
Ensuite, la règle de fonctionnement : FERMER UNE TÂCHE DE SUIVI = CRÉER LA
SUIVANTE (suivi par le % de suivi assuré du tableau de bord).
"""

import argparse
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "scripts"))
import config  # noqa: E402
from qualifier_comptes_actifs import jour, norm, vrai  # noqa: E402

PROPRIETAIRE = "005FAKE00000000010"
OBJET = "Suivi Général"
CAPACITE = 40
# Fériés (jours non ouvrés) — à compléter selon le canton
FERIES = {"2026-12-24", "2026-12-25", "2026-12-26", "2026-12-31", "2027-01-01",
          "2027-01-02", "2027-03-26", "2027-03-29", "2027-05-06", "2027-05-17",
          "2027-08-01", "2027-09-20", "2027-12-24", "2027-12-25", "2027-12-26",
          "2027-12-31", "2028-01-01", "2028-01-02"}
ORDRE_P = {"P1": 0, "P2": 1, "P3": 2}


def jours_ouvres(debut):
    d = debut
    while True:
        if d.weekday() < 5 and d.isoformat() not in FERIES:
            yield d
        d += timedelta(days=1)


def prochain_ouvre(d):
    return next(jours_ouvres(d))


def lots(df):
    df = df.reset_index(drop=True)
    return [("lot1_1", df.iloc[:1]), ("lot2_10", df.iloc[1:11]), ("lot3_reste", df.iloc[11:])]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("suivi")
    ap.add_argument("--capacite", type=int, default=CAPACITE)
    ap.add_argument("--debut", type=lambda s: date.fromisoformat(s))
    ap.add_argument("--proprietaire", default=PROPRIETAIRE)
    ap.add_argument("--attendu", nargs="+", metavar="creer=N redater=N")
    args = ap.parse_args()
    attendu = {}
    for x in args.attendu or []:
        k, _, v = x.partition("=")
        attendu[k.strip()] = int(v)

    p = pd.read_excel(args.suivi, sheet_name="a_traiter", dtype={"Id": str,
                                                                 "tache_a_redater": str})
    if "tache_a_redater" not in p.columns:
        print("✖ colonne tache_a_redater absente : relancer suivre_clients_actifs.py (v7+)")
        return 1
    p = p[p["priorite"].isin(ORDRE_P)].copy()
    p["dernier_contact"] = pd.to_datetime(p["dernier_contact"], errors="coerce")
    p["_p"] = p["priorite"].map(ORDRE_P)
    p = p.sort_values(["_p", "score", "dernier_contact"], ascending=[True, False, True],
                      na_position="first").reset_index(drop=True)

    # ── Calendrier
    debut = args.debut or prochain_ouvre(date.today() + timedelta(days=1))
    jours = jours_ouvres(debut)
    dates = []
    for i in range(len(p)):
        if i % args.capacite == 0:
            j = next(jours)
        dates.append(j)
    p["date_planifiee"] = dates
    p["action"] = p["statut_suivi"].map({"Sans suivi": "créer", "En retard": "redater"})
    vide = p["tache_a_redater"].isna() | (p["tache_a_redater"].astype(str).str.strip()
                                          .isin(["", "nan"]))
    sans_tache = (p["action"] == "redater") & vide
    p.loc[sans_tache, "action"] = "créer"      # sécurité : rien à redater → on crée

    # ── Contrôles sur l'extraction du jour
    conn = sqlite3.connect(RACINE / config.DB)
    t = pd.read_sql("SELECT Id, AccountId, WhatId, Subject, ActivityDate, IsClosed, OwnerId "
                    "FROM staging_task", conn).set_index("Id")
    users = pd.read_sql("SELECT Id, Name, IsActive FROM staging_user", conn).set_index("Id")
    statut = pd.read_sql("SELECT Id, Statut_du_Compte__c AS s FROM staging_account",
                         conn).set_index("Id")["s"]
    owner_ok = conn.execute("SELECT COUNT(*) FROM staging_user WHERE Id = ? AND IsActive IN "
                            "(1, 'true', 'True', '1')", (args.proprietaire,)).fetchone()[0] > 0
    # date de la dernière mesure du pipeline (colonne selon la version de fait_qualite)
    extraction = None
    if "fait_qualite" in {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}:
        cols_fq = [r[1] for r in conn.execute("PRAGMA table_info(fait_qualite)")]
        col = next((c_ for c_ in ["date", "execution", "date_execution", "horodatage"]
                    if c_ in cols_fq), None)
        if col:
            extraction = conn.execute(f'SELECT MAX("{col}") FROM fait_qualite').fetchone()[0]
    conn.close()
    auj = pd.Timestamp(date.today())

    red = p[p["action"] == "redater"].copy()
    red["origine"] = jour(red["tache_a_redater"].map(t["ActivityDate"]))
    red["ouverte"] = red["tache_a_redater"].map(t["IsClosed"])
    red["ouverte"] = ~vrai(red["ouverte"].fillna("true"))
    # une tâche partagée (famille) : une seule fois, à la date la plus proche
    red_u = red.sort_values("date_planifiee").drop_duplicates("tache_a_redater")
    creer = p[p["action"] == "créer"]

    # retards secondaires : autres tâches en retard des clients « En retard »
    ouv = t[~vrai(t["IsClosed"])].copy()
    ouv["_d"] = jour(ouv["ActivityDate"])
    ouv = ouv[(ouv["_d"] < auj) & (ouv["_d"].dt.year < 2090)]   # contrôles compris (03.12)
    sec = ouv[ouv["AccountId"].isin(set(red["Id"]))
              & ~ouv.index.isin(set(red["tache_a_redater"]))].reset_index()
    sec = sec.rename(columns={"Id": "TaskId", "AccountId": "compte_Id"})
    sec["client"] = sec["compte_Id"].map(p.set_index("Id")["Name"]) if "Name" in p else ""
    sec["proprietaire"] = sec["OwnerId"].map(users["Name"])
    sec["proprietaire_actif"] = vrai(sec["OwnerId"].map(users["IsActive"]).fillna("false"))
    sec["tache_redatee_du_client"] = sec["compte_Id"].map(
        red.drop_duplicates("Id").set_index("Id")["tache_a_redater"])
    sec = sec[["compte_Id", "client", "TaskId", "Subject", "_d", "proprietaire",
               "proprietaire_actif", "tache_redatee_du_client"]] \
        .rename(columns={"_d": "echeance"}).sort_values(["client", "echeance"])

    # ── Charge par semaine
    p["semaine"] = pd.to_datetime(p["date_planifiee"]).dt.to_period("W-SUN").dt.start_time.dt.date
    charge = pd.crosstab(p["semaine"], p["priorite"], margins=True, margins_name="TOTAL")
    charge_dep = pd.crosstab(p["semaine"], p["departement"].fillna("(vide)"), margins=True,
                             margins_name="TOTAL")

    h = f"{datetime.now():%Y%m%d_%H%M}"
    sortie = RACINE / "reports" / f"plan_suivis_{h}.xlsx"
    cols = ["Id", "Name", "departement", "priorite", "score", "statut_suivi", "action",
            "date_planifiee", "tache_a_redater", "motifs", "dernier_contact"]
    lisez = [l.rstrip() for l in __doc__[__doc__.index("Règles"):__doc__.index("Produit")]
             .splitlines()]
    with pd.ExcelWriter(sortie, engine="openpyxl") as w:
        pd.DataFrame({"Règles": lisez + ["", f"Capacité : {args.capacite} contacts / jour "
                                             f"ouvré ; début : {debut:%d.%m.%Y}"]}) \
            .to_excel(w, sheet_name="lisez_moi", index=False)
        w.sheets["lisez_moi"].column_dimensions["A"].width = 100
        pl = p[[c for c in cols if c in p.columns]].copy()
        pl["dernier_contact"] = pl["dernier_contact"].dt.date
        pl.to_excel(w, sheet_name="plan", index=False)
        w.sheets["plan"].freeze_panes = "C2"
        w.sheets["plan"].auto_filter.ref = w.sheets["plan"].dimensions
        charge.to_excel(w, sheet_name="charge_par_semaine")
        charge_dep.to_excel(w, sheet_name="charge_par_semaine", startrow=len(charge) + 3)
        sec.assign(echeance=sec["echeance"].dt.date).to_excel(
            w, sheet_name="retards_secondaires", index=False)

    # ── Console : comptages seulement
    fin = {k: max((d for d, pr in zip(p["date_planifiee"], p["priorite"]) if pr == k),
                  default=None) for k in ORDRE_P}
    print(f"Clients à planifier : {len(p)} (P1 {int((p['priorite'] == 'P1').sum())}, "
          f"P2 {int((p['priorite'] == 'P2').sum())}, P3 {int((p['priorite'] == 'P3').sum())})")
    print(f"Capacité {args.capacite} / jour ouvré, à partir du {debut:%d.%m.%Y} : "
          + ", ".join(f"{k} jusqu'au {v:%d.%m.%Y}" for k, v in fin.items() if v))
    print(f"Tâches à créer (« {OBJET} ») : {len(creer)} ; tâches à redater : {len(red_u)} "
          f"(pour {len(red)} clients ; dont famille partagée : {len(red) - len(red_u)}) ; "
          f"sans tâche identifiable → créées : {int(sans_tache.sum())}")
    print(f"Autres tâches en retard des mêmes clients (onglet retards_secondaires, à "
          f"décider, non modifiées) : {len(sec)}")
    print("Charge des 6 premières semaines :")
    print(charge.head(6).to_string())

    if not attendu:
        print(f"\n→ {sortie}  (noms de clients : hors Git, jamais transmis)")
        print("Rien pour Data Loader : relancez avec --attendu creer=N redater=N")
        return 0

    erreurs = []
    for k, n in [("creer", len(creer)), ("redater", len(red_u))]:
        if attendu.get(k, 0) != n:
            erreurs.append(f"{k} : {n} dans le plan, {attendu.get(k, 0)} attendus")
    if not owner_ok:
        erreurs.append(f"propriétaire {args.proprietaire} : pas un utilisateur actif")
    plus_ouvertes = red_u[~red_u["ouverte"] | red_u["origine"].isna() | (red_u["origine"] >= auj)]
    if len(plus_ouvertes):
        erreurs.append(f"{len(plus_ouvertes)} tâche(s) à redater ne sont plus ouvertes et en "
                       "retard : relancer suivre_clients_actifs.py")
    pas_actif = p[p["Id"].map(statut) != "Actif"]
    if len(pas_actif):
        erreurs.append(f"{len(pas_actif)} compte(s) ne sont plus Actif : relancer la qualification "
                       "puis suivre_clients_actifs.py")
    chiffres = re.sub(r"\D", "", str(extraction or ""))[:8]
    if len(chiffres) == 8 and chiffres != f"{date.today():%Y%m%d}":
        erreurs.append(f"dernière mesure du pipeline : {chiffres[6:]}.{chiffres[4:6]}."
                       f"{chiffres[:4]} — lancer le pipeline du jour")
    if erreurs:
        print("\n✖ RIEN N'EST PRODUIT POUR DATA LOADER :")
        for e in erreurs:
            print(f"  · {e}")
        print(f"\n→ {sortie}")
        return 1

    (RACINE / "backups").mkdir(exist_ok=True)
    rollback = RACINE / "backups" / f"rollback_redatage_{h}.csv"
    pd.DataFrame({"Id": red_u["tache_a_redater"],
                  "ActivityDate": red_u["origine"].dt.strftime("%Y-%m-%d")}) \
        .to_csv(rollback, index=False, encoding="utf-8")
    dossier = RACINE / "reports" / "imports" / f"plan_suivis_{h}"
    dossier.mkdir(parents=True, exist_ok=True)
    redater = pd.DataFrame({"Id": red_u["tache_a_redater"],
                            "ActivityDate": pd.to_datetime(red_u["date_planifiee"])
                            .dt.strftime("%Y-%m-%d")})
    nouv = pd.DataFrame({
        "WhatId": creer["Id"], "OwnerId": args.proprietaire, "Subject": OBJET,
        "ActivityDate": pd.to_datetime(creer["date_planifiee"]).dt.strftime("%Y-%m-%d"),
        "Status": "Not Started",
        "Priority": creer["priorite"].map({"P1": "High"}).fillna("Normal"),
        "Description": "Priorité " + creer["priorite"] + " (score " + creer["score"].astype(str)
        + ") : " + creer["motifs"].fillna("").astype(str)})
    print()
    for prefixe, df in [("redater", redater), ("creer", nouv)]:
        for nom, part in lots(df):
            f = dossier / f"{prefixe}_{nom}.csv"
            part.to_csv(f, index=False, encoding="utf-8")
            print(f"{prefixe:<8} {len(part):>5} lignes : {f}")
    print(f"\nRetour arrière du redatage ({len(redater)} tâches, écrit avant chargement) : "
          f"{rollback}")
    print("Data Loader : 1. Update Task (Id, ActivityDate) ; 2. Insert Task (7 colonnes). "
          "Lots 1 → 10 → reste. GARDER les « success » des créations. Validation de la "
          "direction exigée.")
    print(f"→ {sortie}")
    print(f"Données du {date.today():%d.%m.%Y}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())